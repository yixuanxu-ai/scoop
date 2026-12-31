"""The blocks registry server: https://blocks.yixuan.bot.nu/

    python server/app.py                       (127.0.0.1:8095; BLOCKS_DATA=~/blocks-server/data)

One process serves everything: the website (rendered by site/build.py's functions, cached for a minute), the files and JSON that
`blocks pull` reads (the same paths as the old GitHub Pages registry, so a client only needs the new address), and the API for
accounts, organizations, keys, uploads and ratings. Packages are checked by registry/blk.py, the same file vanilla's `blocks build`
runs; their code is never run. Accounts, ratings and download counts are in SQLite (server/accounts.py); packages, their files and
pictures are files under BLOCKS_DATA, laid out as the old registry branch was.

Auth: `Authorization: Bearer <API key>` (blocks login) or the website's session cookie. A cookie only counts on requests that also
send `X-Blocks: 1`, which other sites cannot make a browser send, so forms elsewhere cannot act for a logged-in visitor.
"""

import base64
import binascii
import datetime
import hashlib
import json
import os
import re
import sys
import threading
import time

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "registry"))
sys.path.insert(0, os.path.join(HERE, "..", "site"))
sys.path.insert(0, HERE)
import blk  # noqa: E402
import build  # noqa: E402
import publish  # noqa: E402
from accounts import Refused, Store  # noqa: E402

DATA = os.path.expanduser(os.environ.get("BLOCKS_DATA", "~/blocks-server/data"))
SITE_URL = os.environ.get("BLOCKS_URL", "https://blocks.yixuan.bot.nu/")
MAX_BODY = 8 << 20
COOKIE = "blocks_session"
PAGE_TTL = 60
LIMITS = {"signup": [(3600, 5)], "upload": [(3600, 30)], "rate": [(3600, 30)], "write": [(60, 30)], "key": [(3600, 20)]}
SIGNUPS_PER_DAY = int(os.environ.get("BLOCKS_SIGNUPS_PER_DAY", "300"))
MEDIA_FILE = publish.MEDIA_FILE

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
store = Store(os.path.join(DATA, "registry.db"))
_write = threading.Lock()
_hits, _signups = {}, []
_cache = {"gen": 0, "pages": {}, "metas": None}


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def changed():
    _cache["gen"] += 1
    _cache["pages"].clear()
    _cache["metas"] = None


# -- requests ------------------------------------------------------------------------------------------------------------------
def addr(request):
    peer = request.client.host if request.client else ""
    if peer in ("127.0.0.1", "::1"):                          # behind Caddy: its X-Forwarded-For names the visitor
        return (request.headers.get("x-forwarded-for") or peer).split(",")[0].strip()
    return peer


def limited(request, kind, who=None):
    key = f"{kind}:{who or addr(request)}"
    now = time.time()
    hits = [t for t in _hits.get(key, []) if now - t < max(w for w, _ in LIMITS[kind])]
    for window, most in LIMITS[kind]:
        if sum(1 for t in hits if now - t < window) >= most:
            raise Refused("too many requests. Try again later.", 429)
    hits.append(now)
    _hits[key] = hits


def user_of(request, need=True):
    """The account making the request: an API key or session in Authorization, or the session cookie (with X-Blocks: 1)."""
    tok = None
    h = request.headers.get("authorization") or ""
    if h.lower().startswith("bearer "):
        tok = h[7:].strip()
    elif request.cookies.get(COOKIE) and (request.method == "GET" or request.headers.get("x-blocks") == "1"):
        tok = request.cookies.get(COOKIE)
    u = store.who(tok)
    if need and not u:
        raise Refused("not logged in.", 401, fix="blocks login, or log in on the website.")
    if u:
        u["_token"] = tok
    return u


async def body(request):
    n = int(request.headers.get("content-length") or 0)
    if n > MAX_BODY:
        raise Refused(f"the request is larger than {MAX_BODY >> 20} MiB.", 413)
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            raise Refused(f"the request is larger than {MAX_BODY >> 20} MiB.", 413)
    return data


async def json_body(request):
    try:
        b = json.loads(await body(request) or b"{}")
    except ValueError:
        raise Refused("the request is not JSON.") from None
    if not isinstance(b, dict):
        raise Refused("the request is not a JSON object.")
    return b


@app.exception_handler(Refused)
async def refused(request, exc):
    return JSONResponse({"ok": False, "error": exc.error, "why": exc.why, "fix": exc.fix}, status_code=exc.status)


@app.middleware("http")
async def headers(request, call_next):
    r = await call_next(request)
    r.headers.setdefault("X-Content-Type-Options", "nosniff")
    r.headers.setdefault("Referrer-Policy", "same-origin")
    if r.headers.get("content-type", "").startswith("text/html"):
        r.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
                                                        "script-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
    return r


# -- the data, as the pages want it --------------------------------------------------------------------------------------------
def metas():
    if _cache["metas"] is None:
        out = {}
        pk = os.path.join(DATA, "packages")
        for pub in sorted(os.listdir(pk)) if os.path.isdir(pk) else []:
            if os.path.isdir(os.path.join(pk, pub)):
                for f in sorted(os.listdir(os.path.join(pk, pub))):
                    if f.endswith(".json"):
                        with open(os.path.join(pk, pub, f)) as fh:
                            m = json.load(fh)
                        out[f"{m['publisher']}/{m['name']}"] = m
        _cache["metas"] = out
    return _cache["metas"]


def avatar_url(acct):
    return f"/avatars/{acct['name']}" + (f"?v={acct['avatar'][-12:]}" if acct and acct.get("avatar") else "")


def profile(name):
    a = store.account(name) or {"name": name, "kind": "user", "display": "", "bio": "", "link": "", "location": "", "avatar": "", "created": None}
    return {"login": a["name"], "type": "Organization" if a["kind"] == "org" else "User", "name": a["display"] or None, "bio": a["bio"] or None,
            "avatar": avatar_url(a), "blog": a["link"] or None, "location": a["location"] or None, "company": None,
            "since": time.strftime("%Y", time.gmtime(a["created"])) if a.get("created") else None}


def index_rows():
    ms = metas()
    ratings = {}
    for r in store.ratings():
        ratings.setdefault(r["package"], []).append(r)
    dl = store.downloads()
    t = datetime.date.fromisoformat(today())
    days = lambda a, b: {(t - datetime.timedelta(days=i)).isoformat() for i in range(a, b)}  # noqa: E731
    week, before = days(0, 7), days(7, 14)
    rows = []
    for key, m in ms.items():
        rv = ratings.get(key, [])
        avg = sum(r["stars"] for r in rv) / len(rv) if rv else 0.0
        d = dl.get(key, {})
        lv = m["versions"][m["latest"]]
        acct = store.account(m["publisher"])
        rows.append({"id": key, "publisher": m["publisher"], "name": m["name"], "latest": m["latest"], "description": lv["description"],
                     "author": lv["author"], "blocks": [b["name"] for b in lv["blocks"]], "keywords": lv.get("keywords", []),
                     "updated": max(v["uploaded"] for v in m["versions"].values()),
                     "first": m.get("first") or min(v["uploaded"] for v in m["versions"].values()),
                     "logo": (lv.get("logo") or {}).get("file"), "rating": round(avg, 2), "ratings": len(rv),
                     "score": round(build.score(avg, len(rv)), 4), "downloads": sum(d.values()), "week": sum(n for k, n in d.items() if k in week),
                     "before": sum(n for k, n in d.items() if k in before), "org": bool(acct and acct["kind"] == "org")})
    rows.sort(key=lambda r: r["updated"], reverse=True)
    return rows


def cached(key, make):
    hit = _cache["pages"].get(key)
    if hit and time.time() - hit[0] < PAGE_TTL:
        return hit[1]
    html_ = make()
    _cache["pages"][key] = (time.time(), html_)
    return html_


def html(text, status=200):
    return HTMLResponse(text, status_code=status, headers={"Cache-Control": "no-cache"})


def not_found():
    return html(build.page("Not found · blocks", '<h1 class="pt">Not found</h1><p>No page here. <a href="/">Back to blocks</a> or '
                                                 '<a href="/search.html">search</a>.</p>', "/"), 404)


# -- pages ---------------------------------------------------------------------------------------------------------------------
@app.get("/")
def discover():
    def make():
        rows = index_rows()
        return build.discover_page(rows, build.lists_of(rows, today()), today(), "/")
    return html(cached("/" + today(), make))


@app.get("/search.html")
def search():
    return html(cached("search", lambda: build.search_page("/")))


STATIC_PAGES = {"help.html": "Help", "login.html": "Log in", "signup.html": "Sign up", "account.html": "Your account", "claim.html": "Set your password"}


@app.get("/{page}.html")
def static_page(page: str):
    fname = page + ".html"
    if fname not in STATIC_PAGES:
        return not_found()

    def make():
        with open(os.path.join(HERE, "..", "site", fname)) as fh:
            return build.page(f"{STATIC_PAGES[fname]} · blocks", fh.read().replace("{KEY_URL}", "/account.html#keys"), "/")
    return html(cached(fname, make))


@app.get("/p/{pub}/{name}/")
@app.get("/p/{pub}/{name}/{ver}/")
def package(pub: str, name: str, ver: str = None):
    m = metas().get(f"{pub}/{name}")
    if not m or (ver and ver not in m["versions"]):
        return not_found()

    def make():
        v = ver or m["latest"]
        row = next(r for r in index_rows() if r["id"] == f"{pub}/{name}")
        reviews = [{"login": r["login"], "stars": r["stars"], "review": r["review"], "version": r["version"],
                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(r["at"]))} for r in store.ratings(f"{pub}/{name}")]
        rec = m["versions"][v]
        with open(os.path.join(DATA, rec["file"]), "rb") as fh:
            import io
            import zipfile
            z = zipfile.ZipFile(io.BytesIO(fh.read()))
        zfiles = [(i.filename, i.file_size) for i in z.infolist()]
        readme = build.render_readme(z.read("README.md").decode("utf-8", "replace")) if rec.get("readme") else ""
        return build.package_page(m, v, readme, "/", row, profile(pub), reviews, zfiles)
    return html(cached(f"p/{pub}/{name}/{ver}", make))


@app.get("/user/{name}/")
def user_page(name: str):
    a = store.account(name)
    rows = [r for r in index_rows() if r["publisher"] == name]
    if not a and not rows:
        return not_found()

    def make():
        members = orgs = None
        if a and a["kind"] == "org":
            members = [dict(m, avatar_url=avatar_url(m)) for m in store.members(a["id"])]
        elif a:
            orgs = [dict(o, avatar_url=avatar_url(o)) for o in store.orgs_of(a["id"])]
        return build.profile_page(profile(name), rows, "/", members=members, orgs=orgs)
    return html(cached(f"user/{name}", make))


@app.get("/user/{name}")
def user_slash(name: str):
    return RedirectResponse(f"/user/{name}/", 301)


@app.get("/p/{pub}/{name}")
def package_slash(pub: str, name: str):
    return RedirectResponse(f"/p/{pub}/{name}/", 301)


# -- files ---------------------------------------------------------------------------------------------------------------------
def data_file(*parts):
    p = os.path.realpath(os.path.join(DATA, *parts))
    if not p.startswith(os.path.realpath(DATA) + os.sep) or not os.path.isfile(p):
        return None
    return p


@app.get("/assets/{name}")
def asset(name: str):
    p = os.path.realpath(os.path.join(HERE, "..", "site", "assets", name))
    if not p.startswith(os.path.realpath(os.path.join(HERE, "..", "site", "assets")) + os.sep) or not os.path.isfile(p):
        return Response(status_code=404)
    return FileResponse(p, headers={"Cache-Control": "public, max-age=3600"})


@app.get("/files/{pub}/{name}/{fname}")
def package_file(pub: str, name: str, fname: str, request: Request):
    p = data_file("files", pub, name, fname)
    if not p or not re.fullmatch(r"[a-z0-9-]+-[0-9a-z.]+\.(blk|sop)", fname):
        return Response(status_code=404)
    if request.method == "GET" and f"{pub}/{name}" in metas():
        store.count_download(f"{pub}/{name}", today())
    return FileResponse(p, media_type="application/zip", headers={"Cache-Control": "no-cache"})


@app.get("/media/{pub}/{name}/{ver}/{fname}")
def media(pub: str, name: str, ver: str, fname: str):
    p = data_file("media", pub, name, ver, fname)
    if not p or not MEDIA_FILE.fullmatch(fname):
        return Response(status_code=404)
    kind = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[fname.rsplit(".", 1)[1]]
    return FileResponse(p, media_type=kind, headers={"Cache-Control": "public, max-age=86400, immutable"})


@app.get("/avatars/{name}")
def avatar(name: str):
    a = store.account(name)
    if a and a["avatar"]:
        p = data_file(a["avatar"])
        if p:
            kind = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}[p.rsplit(".", 1)[1]]
            return FileResponse(p, media_type=kind, headers={"Cache-Control": "public, max-age=300"})
    # no picture: the first letter on a colour of the name
    n = (name or "?")[:1].upper()
    h = build.fnv(name or "") % 360
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="hsl({h} 35% 88%)"/>'
           f'<text x="32" y="43" font-family="Archivo, system-ui, sans-serif" font-size="30" font-weight="600" text-anchor="middle" '
           f'fill="hsl({h} 30% 30%)">{build.e(n)}</text></svg>')
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=300"})


@app.get("/api/index.json")
def api_index():
    return JSONResponse(index_rows(), headers={"Cache-Control": "no-cache"})


@app.get("/api/{pub}/{name}.json")
def api_package(pub: str, name: str):
    m = metas().get(f"{pub}/{name}")
    if not m:
        return JSONResponse({"error": "no such package"}, status_code=404)
    return JSONResponse(m, headers={"Cache-Control": "no-cache"})


# -- accounts ------------------------------------------------------------------------------------------------------------------
def session_response(payload, tok, expires):
    r = JSONResponse(payload)
    r.set_cookie(COOKIE, tok, max_age=int(expires - time.time()), httponly=True, secure=SITE_URL.startswith("https"), samesite="lax", path="/")
    return r


def me_of(u):
    return {"ok": True, "name": u["name"], "display": u["display"], "bio": u["bio"], "link": u["link"], "location": u["location"],
            "avatar": avatar_url(u), "orgs": store.orgs_of(u["id"]), "token": u["token_kind"], "expires": u["token_expires"]}


@app.post("/api/signup")
async def signup(request: Request):
    limited(request, "signup")
    now = time.time()
    _signups[:] = [t for t in _signups if now - t < 86400]
    if len(_signups) >= SIGNUPS_PER_DAY:
        raise Refused("sign-ups are closed for today. Try again tomorrow.", 503)
    b = await json_body(request)
    uid = store.signup(b.get("name"), b.get("password"), b.get("display", ""))
    _signups.append(now)
    changed()
    if b.get("want") == "key":
        key, exp = store.issue(uid, "key", "blocks signup")
        return JSONResponse({"ok": True, "name": store.account_by_id(uid)["name"], "key": key, "expires": exp})
    tok, exp = store.issue(uid, "web")
    return session_response({"ok": True, "name": store.account_by_id(uid)["name"]}, tok, exp)


@app.post("/api/login")
async def login(request: Request):
    b = await json_body(request)
    uid = store.login(b.get("name"), b.get("password"), addr(request))
    name = store.account_by_id(uid)["name"]
    if b.get("want") == "key":                                 # blocks login: a key for the terminal, forgotten in 14 days
        key, exp = store.issue(uid, "key", str(b.get("label") or "blocks login"))
        return JSONResponse({"ok": True, "name": name, "key": key, "expires": exp})
    tok, exp = store.issue(uid, "web")
    return session_response({"ok": True, "name": name}, tok, exp)


@app.post("/api/claim")
async def claim(request: Request):
    limited(request, "signup")
    b = await json_body(request)
    uid = store.claim(b.get("token"), b.get("password"))
    tok, exp = store.issue(uid, "web")
    return session_response({"ok": True, "name": store.account_by_id(uid)["name"]}, tok, exp)


@app.post("/api/logout")
async def logout(request: Request):
    u = user_of(request, need=False)
    if u:
        store.revoke(u["_token"])
    r = JSONResponse({"ok": True})
    r.delete_cookie(COOKIE, path="/")
    return r


@app.get("/api/me")
def me(request: Request):
    u = user_of(request, need=False)
    if not u:
        return JSONResponse({"ok": False, "error": "not logged in."}, status_code=401 if request.headers.get("authorization") else 200,
                            headers={"Cache-Control": "no-store"})
    return JSONResponse(me_of(u), headers={"Cache-Control": "no-store"})


def target(request, u, name):
    """The account a change is for: yourself, or an organization you own."""
    if not name or name == u["name"]:
        return u
    a = store.account(name)
    if not a or a["kind"] != "org" or store.role(a["id"], u["id"]) != "owner":
        raise Refused(f"you cannot change {name}.", 403)
    return a


@app.post("/api/profile")
async def set_profile(request: Request):
    u = user_of(request)
    limited(request, "write", u["name"])
    b = await json_body(request)
    a = target(request, u, b.get("account"))
    store.update_profile(a["id"], **{k: b.get(k) for k in ("display", "bio", "link", "location")})
    changed()
    return {"ok": True}


@app.post("/api/avatar")
async def set_avatar(request: Request, account: str = None):
    u = user_of(request)
    limited(request, "write", u["name"])
    a = target(request, u, account)
    data = await body(request)
    if not data:
        store.set_avatar(a["id"], "")
        changed()
        return {"ok": True}
    try:
        fmt, w, h = blk.picture(data, "the picture")
    except blk.PackageError as ex:
        raise Refused(ex.message, why=ex.why, fix=ex.fix) from None
    rel = f"avatars/{a['name']}-{hashlib.sha256(data).hexdigest()[:12]}.{fmt.replace('jpeg', 'jpg')}"
    os.makedirs(os.path.join(DATA, "avatars"), exist_ok=True)
    with open(os.path.join(DATA, rel), "wb") as f:
        f.write(data)
    old = a["avatar"]
    store.set_avatar(a["id"], rel)
    if old and old != rel and data_file(old):
        os.remove(os.path.join(DATA, old))
    changed()
    return {"ok": True, "avatar": avatar_url(store.account_by_id(a["id"]))}


@app.post("/api/password")
async def set_password(request: Request):
    u = user_of(request)
    b = await json_body(request)
    store.login(u["name"], b.get("old"), addr(request))
    store.set_password(u["id"], b.get("new"))
    tok, exp = store.issue(u["id"], "web")
    return session_response({"ok": True}, tok, exp)


@app.get("/api/keys")
def list_keys(request: Request):
    u = user_of(request)
    return {"ok": True, "keys": store.keys(u["id"])}


@app.post("/api/keys")
async def new_key(request: Request):
    u = user_of(request)
    limited(request, "key", u["name"])
    b = await json_body(request)
    key, exp = store.issue(u["id"], "key", str(b.get("label") or "API key"))
    return {"ok": True, "key": key, "expires": exp}


@app.delete("/api/keys/{kid}")
def drop_key(kid: str, request: Request):
    u = user_of(request)
    store.revoke_key(u["id"], kid)
    return {"ok": True}


@app.post("/api/orgs")
async def new_org(request: Request):
    u = user_of(request)
    limited(request, "write", u["name"])
    b = await json_body(request)
    store.create_org(u["id"], b.get("name"), b.get("display", ""))
    changed()
    return {"ok": True, "name": store.check_name(b.get("name"))}


@app.post("/api/orgs/{org}/members")
async def set_member(org: str, request: Request):
    u = user_of(request)
    limited(request, "write", u["name"])
    a = store.account(org)
    if not a or a["kind"] != "org":
        raise Refused(f"there is no organization {org}.", 404)
    b = await json_body(request)
    store.set_member(a["id"], u["id"], (b.get("name") or "").lower(), b.get("role"))
    changed()
    return {"ok": True, "members": store.members(a["id"])}


@app.get("/api/orgs/{org}/members")
def get_members(org: str):
    a = store.account(org)
    if not a or a["kind"] != "org":
        raise Refused(f"there is no organization {org}.", 404)
    return {"ok": True, "members": [{"name": m["name"], "role": m["role"]} for m in store.members(a["id"])]}


# -- uploads and ratings -------------------------------------------------------------------------------------------------------
def b64(s, what):
    try:
        return base64.b64decode(s or "", validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise Refused(f"the {what} is not base64.") from None


@app.post("/api/upload")
async def upload(request: Request):
    u = user_of(request)
    limited(request, "upload", u["name"])
    b = await json_body(request)
    pub = (b.get("publisher") or u["name"]).lower()
    acct = store.may_publish(u, pub)
    data = b64(b.get("package"), "package")
    if not 0 < len(data) <= blk.MAX_PACKAGE:
        raise Refused(f"the package is empty or larger than {blk.MAX_PACKAGE >> 10} KiB.")
    try:
        info, _ = blk.unpack(data)
    except blk.PackageError as ex:
        raise Refused(ex.message, why=ex.why, fix=ex.fix) from None
    name, ver = info["name"], info["version"]
    pics = {}
    media = b.get("media") or []
    if not isinstance(media, list) or len(media) > 1 + blk.MAX_IMAGES:
        raise Refused("too many pictures.")
    for x in media:
        f = x.get("file") if isinstance(x, dict) else None
        if not isinstance(f, str) or not MEDIA_FILE.fullmatch(f) or f in pics:
            raise Refused("pictures are logo and image-1 to image-6, .png, .jpg or .webp.")
        pb = b64(x.get("data"), f)
        try:
            fmt, w, h = blk.picture(pb, f)
        except blk.PackageError as ex:
            raise Refused(ex.message, why=ex.why, fix=ex.fix) from None
        if f.rsplit(".", 1)[1] != fmt.replace("jpeg", "jpg"):
            raise Refused(f"{f} is a {fmt.upper()} picture; its name says otherwise.")
        pics[f] = (pb, fmt, w, h)
    with _write:
        meta = metas().get(f"{pub}/{name}")
        if meta and ver in meta["versions"]:
            raise Refused(f"{pub}/{name}@{ver} is already published.", 409, "a published version never changes.", "raise version in blocks.yml and build again.")
        try:
            publish.record(DATA, pub, name, ver, data, info, None, now_iso(), pics, None, u["name"] if pub != u["name"] else None)
        except publish.Refused as ex:
            raise Refused(ex.error, 409, ex.why, ex.fix) from None
        changed()
    url = f"{SITE_URL}p/{pub}/{name}/{ver}/"
    return {"ok": True, "url": url, "package": f"{pub}/{name}", "version": ver, "publisher_kind": acct["kind"]}


@app.post("/api/rate")
async def rate(request: Request):
    u = user_of(request)
    limited(request, "rate", u["name"])
    b = await json_body(request)
    key = str(b.get("package") or "").lower()
    m = metas().get(key)
    if not m:
        raise Refused(f"the registry has no package {key}.", 404)
    stars = b.get("stars")
    store.rate(u, key, store.account(m["publisher"]) or {"id": -1, "kind": "user"}, stars if isinstance(stars, int) else -1,
               b.get("review"), m["latest"])
    changed()
    return {"ok": True, "package": key, "stars": stars}


@app.get("/api/rating/{pub}/{name}")
def my_rating(pub: str, name: str, request: Request):
    u = user_of(request)
    mine = next((r for r in store.ratings(f"{pub}/{name}") if r["login"] == u["name"]), None)
    return {"ok": True, "stars": mine["stars"] if mine else 0, "review": mine["review"] if mine else ""}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("BLOCKS_HOST", "127.0.0.1"), port=int(os.environ.get("BLOCKS_PORT", "8095")),
                proxy_headers=False, server_header=False, log_level="warning")
