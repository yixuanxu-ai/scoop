"""The package storage the registry server uses (record, MEDIA_FILE), and how uploads were published from GitHub issues before the
registry had its own server (https://blocks.yixuan.bot.nu/, server/app.py); that part is no longer run.

It was run by .github/workflows/publish.yml when an issue was opened.

`blocks upload` stores the .blk in a secret gist of the uploader and opens an issue titled `publish <user>/<package>@<version>` whose body
holds a JSON request. This checks, in order:

  1. the issue was opened by the publisher named in the title, or by a public member of the GitHub organization named there
     (packages live under their uploader's GitHub name, or an organization's),
  2. the gist belongs to the uploader, and holds exactly the bytes the request names (size and SHA-256), for the package and for
     each of its pictures,
  3. the .blk is well formed and its code passes the same check `blocks build` runs (registry/blk.py; the code is never run), and
     the pictures are PNG, JPEG or WebP of a sane size (only their headers are read),
  4. the version is new: a published version never changes. A new version is how a package is updated.

Then it puts a copy of the file on the package's GitHub release (whose download counts rank the website's lists), adds the file, its
pictures and its record to the `registry` branch, answers on the issue and closes it. Untrusted text (the issue, the gist) only ever
goes through this script, never into a shell command.

vanilla 0.3.0, where the tool was called scoop, still uploads: its marker, its request key and its .sop.b64 gist file are accepted,
and it is answered with its own marker. Its packages are stored as .blk, the same format.
"""

import base64
import binascii
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blk as sop  # noqa: E402

MARK = "<!-- blocks:upload -->"
RESULT = "<!-- blocks:result "
OLD_MARK, OLD_RESULT = "<!-- scoop:upload -->", "<!-- scoop:result "       # vanilla 0.3.0
SITE = os.environ.get("BLOCKS_SITE", "https://yixuanxu-ai.github.io/blocks/")
MEDIA_FILE = re.compile(r"(logo|image-[1-6])\.(png|jpg|webp)")
BOT = ("-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com")


class Refused(Exception):
    def __init__(self, error, why=None, fix=None):
        super().__init__(error)
        self.error, self.why, self.fix = error, why, fix


class GitHub:
    def __init__(self, token, repo, api="https://api.github.com"):
        self.token, self.repo, self.api = token, repo, api
        self.result_mark = RESULT

    def call(self, method, path, body=None, token=True, raw=None, ctype="application/json", base=None):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "blocks-registry", "X-GitHub-Api-Version": "2022-11-28",
                   "Content-Type": ctype}
        if token:
            headers["Authorization"] = f"Bearer {self.token}"
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        req = urllib.request.Request((base or self.api) + path, method=method, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read(sop.MAX_PACKAGE * 2 + 65536)
        except urllib.error.HTTPError as e:
            e.msg = f"{e.msg} ({method} {path})"
            raise
        return json.loads(data) if data else None

    def gist(self, gid):
        """Actions' token cannot read gists, so this asks without one: GitHub serves a secret gist to anyone who has its id,
        and says who owns it. Unauthenticated calls have a small hourly limit, hence the retries."""
        for attempt in range(4):
            try:
                return self.call("GET", f"/gists/{gid}", token=False)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise Refused("the upload's gist does not exist.", "it was deleted before the registry read it.", "run blocks upload again.") from None
                if e.code not in (403, 429) or attempt == 3:
                    raise
                time.sleep(20 * (attempt + 1))

    def raw(self, url):
        if not re.fullmatch(r"https://gist\.githubusercontent\.com/[\w./-]+", url):
            raise Refused("the gist's file is not on gist.githubusercontent.com.")
        req = urllib.request.Request(url, headers={"User-Agent": "blocks-registry"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read(sop.MAX_PACKAGE * 2 + 16)

    def answer(self, number, result, text):
        self.call("POST", f"/repos/{self.repo}/issues/{number}/comments", {"body": f"{self.result_mark}{json.dumps(result)} -->\n{text}"})
        self.call("PATCH", f"/repos/{self.repo}/issues/{number}", {"state": "closed", "state_reason": "completed" if result["ok"] else "not_planned",
                                                                    "labels": ["published" if result["ok"] else "refused"]})

    def dispatch_site(self):
        self.call("POST", f"/repos/{self.repo}/actions/workflows/site.yml/dispatches", {"ref": "main"})

    def account(self, login):
        """GitHub's public profile of a user or organization; None if there is none."""
        try:
            return self.call("GET", f"/users/{login}")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def public_member(self, org, login):
        try:
            self.call("GET", f"/orgs/{org}/public_members/{login}")
            return True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
            raise

    def release_asset(self, pub, name, filename, data):
        """Put `data` on the package's release (tag blocks/<pub>/<name>, made on first use) as `filename`. Returns its download URL.
        GitHub counts its downloads; the registry's lists use them."""
        tag = f"blocks/{pub}/{name}"
        try:
            rel = self.call("GET", f"/repos/{self.repo}/releases/tags/{tag}")
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            rel = self.call("POST", f"/repos/{self.repo}/releases", {"tag_name": tag, "target_commitish": "main", "name": f"{pub}/{name}",
                                                                     "body": f"Files of {pub}/{name}. Pull it with: blocks pull {pub}/{name}",
                                                                     "make_latest": "false"})
        for a in rel.get("assets") or []:
            if a["name"] == filename:                  # left by a publish that failed later: replace it
                self.call("DELETE", f"/repos/{self.repo}/releases/assets/{a['id']}")
        up = self.call("POST", f"/repos/{self.repo}/releases/{rel['id']}/assets?name={filename}", raw=data, ctype="application/zip",
                       base="https://uploads.github.com")
        return up["browser_download_url"]


def is_old(issue):
    """Was the issue written by vanilla 0.3.0's scoop upload? (It then reads only its own answer marker.)"""
    body = issue.get("body") or ""
    return OLD_MARK in body and MARK not in body


def read_request(issue, gh=None):
    """The publisher, package, version and request from an upload issue; None if the issue is not an upload.
    `gh` answers whether an uploader who is not the publisher is a public member of the publisher's organization."""
    m = re.fullmatch(r"publish ([A-Za-z0-9-]+)/([a-z0-9-]+)@([0-9a-z.]+)", (issue.get("title") or "").strip())
    body = issue.get("body") or ""
    if not m:
        if MARK in body or OLD_MARK in body:
            raise Refused("the issue's title is not `publish <user>/<package>@<version>`.", None, "upload with blocks upload, which writes it.")
        return None
    pub, name, ver = m.group(1).lower(), m.group(2), m.group(3)
    user = issue.get("user") or {}
    login = (user.get("login") or "").lower()
    if user.get("type") != "User":
        raise Refused("uploads come from user accounts.")
    if login != pub:
        acct = gh.account(pub) if gh else None
        if not acct or acct.get("type") != "Organization":
            raise Refused(f"{user.get('login')} cannot publish under {pub}.", "packages are published under the uploader's GitHub name, or a "
                          "GitHub organization the uploader is a public member of.", f"publish it as {login}/{name}@{ver}.")
        if not gh.public_member(pub, login):
            raise Refused(f"{user.get('login')} is not a public member of {pub}.", "the registry publishes under an organization only for its "
                          "public members.", f"make your membership public at https://github.com/orgs/{pub}/people, then upload again.")
    j = re.search(r"```json\n(\{.{1,4000}?\})\n```", body, re.S)
    if (MARK not in body and OLD_MARK not in body) or not j:
        raise Refused("the issue has no upload request.", "blocks upload writes one.", "upload with: blocks upload dist/")
    try:
        req = json.loads(j.group(1))
    except ValueError:
        raise Refused("the upload request is not JSON.") from None
    if isinstance(req, dict) and "blocks" not in req and "scoop" in req:
        req["blocks"] = req.pop("scoop")
    want = {"blocks": int, "package": str, "version": str, "sha256": str, "size": int, "gist": str}
    if not isinstance(req, dict) or any(not isinstance(req.get(k), t) for k, t in want.items()) or req["blocks"] != 1:
        raise Refused("the upload request is incomplete.", None, "update vanilla, then blocks upload again.")
    media = req.setdefault("media", [])
    if not isinstance(media, list) or len(media) > 1 + sop.MAX_IMAGES or any(
            not isinstance(x, dict) or not isinstance(x.get("file"), str) or not MEDIA_FILE.fullmatch(x["file"]) or not isinstance(x.get("size"), int)
            or not 0 < x["size"] <= sop.MAX_IMAGE or not re.fullmatch(r"[0-9a-f]{64}", str(x.get("sha256"))) for x in media) \
            or len({x["file"].split(".")[0] for x in media}) != len(media):
        raise Refused("the upload request lists bad pictures.", "pictures are logo and image-1 to image-6, PNG, JPEG or WebP, each at most "
                      f"{sop.MAX_IMAGE >> 10} KiB.")
    req["uploader"] = login
    if req["package"] != name or req["version"] != ver:
        raise Refused("the title and the upload request name different packages.")
    if not re.fullmatch(r"[0-9a-f]{64}", req["sha256"]) or not re.fullmatch(r"[0-9a-f]{20,40}", req["gist"]) or not 0 < req["size"] <= sop.MAX_PACKAGE:
        raise Refused("the upload request has a bad checksum, gist or size.")
    if not sop.PUBLISHER.fullmatch(pub) or not sop.NAME.fullmatch(name):
        raise Refused(f"{pub}/{name} is not a valid package name.")
    try:
        sop.version_key(ver)
    except sop.PackageError as e:
        raise Refused(e.message, e.why, e.fix) from None
    return pub, name, ver, req


def fetch_upload(gh, pub, name, ver, req):
    """The package's bytes, its checked metadata and its checked pictures {file: (bytes, format, width, height)}."""
    g = gh.gist(req["gist"])
    owner = ((g.get("owner") or {}).get("login") or "").lower()
    if owner != req.get("uploader", pub):
        raise Refused("the gist does not belong to the uploader.")
    files = g.get("files") or {}
    stem = f"{name}-{ver}"
    pkg = next((f for f in (f"{stem}.blk.b64", f"{stem}.sop.b64") if f in files), None)
    want = {pkg} | {f"{stem}.{x['file']}.b64" for x in req["media"]}
    if pkg is None or set(files) != want:
        raise Refused(f"the gist should hold {stem}.blk.b64" + (" and the pictures the request lists" if req["media"] else "") + ", and nothing else.")

    def read(fname, size, digest, what):
        f = files[fname]
        text = gh.raw(f["raw_url"]) if f.get("truncated") or not f.get("content") else f["content"].encode()
        try:
            b = base64.b64decode(text.strip(), validate=True)
        except (binascii.Error, ValueError):
            raise Refused(f"the gist's {what} is not base64.") from None
        if len(b) != size or sop.sha256(b) != digest:
            raise Refused(f"the gist's {what} does not match the upload request.", "it changed between the upload and the check.", "run blocks upload again.")
        return b

    data = read(pkg, req["size"], req["sha256"], "package")
    try:
        info, _ = sop.unpack(data)
    except sop.PackageError as e:
        raise Refused(e.message, e.why, e.fix) from None
    if info["name"] != name or info["version"] != ver:
        raise Refused(f"the file is {info['name']}@{info['version']}, not {name}@{ver}.")
    media = {}
    for x in req["media"]:
        b = read(f"{stem}.{x['file']}.b64", x["size"], x["sha256"], x["file"])
        try:
            fmt, w, h = sop.picture(b, x["file"])
        except sop.PackageError as e:
            raise Refused(e.message, e.why, e.fix) from None
        if x["file"].rsplit(".", 1)[1] != fmt.replace("jpeg", "jpg"):
            raise Refused(f"{x['file']} is a {fmt.upper()} picture; its name says otherwise.")
        media[x["file"]] = (b, fmt, w, h)
    return data, info, media


def record(data_dir, pub, name, ver, data, info, issue_number, now, media=None, download=None, uploader=None):
    """Add the file, its pictures and its entry to the registry checkout. Returns the files changed."""
    meta_path = os.path.join(data_dir, "packages", pub, f"{name}.json")
    try:
        with open(meta_path) as f:
            meta = json.load(f)
    except FileNotFoundError:
        meta = {"publisher": pub, "name": name, "versions": {}}
    if ver in meta["versions"]:
        raise Refused(f"{pub}/{name}@{ver} is already published.", "a published version never changes.", "raise version in blocks.yml and build again.")
    rel = f"files/{pub}/{name}/{name}-{ver}.blk"
    entry = {k: v for k, v in info.items() if k not in ("files", "format")}
    entry.update({"sha256": sop.sha256(data), "size": len(data), "file": rel, "uploaded": now, "issue": issue_number,
                  "readme": "README.md" in info["files"]})
    if download:
        entry["download"] = download
    if uploader and uploader != pub:
        entry["uploader"] = uploader
    changed = []
    for fname, (b, fmt, w, h) in sorted((media or {}).items()):
        mrel = f"media/{pub}/{name}/{ver}/{fname}"
        os.makedirs(os.path.join(data_dir, os.path.dirname(mrel)), exist_ok=True)
        with open(os.path.join(data_dir, mrel), "wb") as f:
            f.write(b)
        changed.append(mrel)
        pic = {"file": mrel, "width": w, "height": h}
        if fname.startswith("logo."):
            entry["logo"] = pic
        else:
            entry.setdefault("images", []).append(pic)
    meta.setdefault("first", now)
    meta["versions"][ver] = entry
    stable = [v for v in meta["versions"] if not sop.is_pre(v)]
    meta["latest"] = max(stable or meta["versions"], key=sop.version_key)
    os.makedirs(os.path.dirname(meta_path), exist_ok=True)
    os.makedirs(os.path.join(data_dir, os.path.dirname(rel)), exist_ok=True)
    with open(os.path.join(data_dir, rel), "wb") as f:
        f.write(data)
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=1, sort_keys=True)
    return [rel, os.path.relpath(meta_path, data_dir)] + changed


def git(data_dir, *args):
    return subprocess.run(["git", "-C", data_dir, *args], check=True, capture_output=True, text=True).stdout


def commit(data_dir, message, change):
    """Run change(data_dir) -> [paths] on the latest registry branch and push, starting again if someone else pushed first.
    (Uploads, ratings and the daily statistics all write to it.)"""
    for attempt in range(6):
        git(data_dir, "fetch", "-q", "origin", "registry")
        git(data_dir, "reset", "-q", "--hard", "origin/registry")
        changed = change(data_dir)
        if not changed:
            return
        git(data_dir, "add", "--", *changed)
        if not git(data_dir, "status", "--porcelain"):
            return
        git(data_dir, *BOT, "commit", "-q", "-m", message)
        try:
            git(data_dir, "push", "-q", "origin", "HEAD:registry")
            return
        except subprocess.CalledProcessError:
            time.sleep(2 + 3 * attempt)
    raise RuntimeError("could not push to the registry branch")


def main():
    with open(os.environ["GITHUB_EVENT_PATH"]) as f:
        issue = json.load(f)["issue"]
    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"])
    data_dir = os.environ.get("BLOCKS_DATA", "data")
    if is_old(issue):
        gh.result_mark = OLD_RESULT
    try:
        r = read_request(issue, gh)
        if r is None:
            print("not an upload")
            return 0
        pub, name, ver, req = r
        data, info, media = fetch_upload(gh, pub, name, ver, req)
        if os.path.exists(os.path.join(data_dir, "packages", pub, f"{name}.json")):
            with open(os.path.join(data_dir, "packages", pub, f"{name}.json")) as f:
                if ver in json.load(f)["versions"]:
                    raise Refused(f"{pub}/{name}@{ver} is already published.", "a published version never changes.",
                                  "raise version in blocks.yml and build again.")
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            download = gh.release_asset(pub, name, f"{name}-{ver}.blk", data)
        except Exception as e:                     # the website's copy still serves it; only the count is lost
            print(f"could not put it on the release: {e}")
            download = None
        commit(data_dir, f"publish {pub}/{name}@{ver} (#{issue['number']})",
               lambda d: record(d, pub, name, ver, data, info, issue["number"], now, media, download, req["uploader"]))
    except Refused as e:
        print(f"refused: {e.error}")
        gh.answer(issue["number"], {"ok": False, "error": e.error, "why": e.why, "fix": e.fix},
                  f"**Refused.** {e.error}" + (f"\n\nWhy: {e.why}" if e.why else "") + (f"\n\nFix: {e.fix}" if e.fix else ""))
        return 0
    except Exception as e:
        print(f"failed: {type(e).__name__}: {e}")
        gh.answer(issue["number"], {"ok": False, "error": "the registry failed while publishing; nothing was published.", "fix": "try again later."},
                  "**Not published:** the registry failed while publishing (see the workflow log). Nothing was published; try again.")
        return 1
    url = f"{SITE}p/{pub}/{name}/{ver}/"
    blocks = ", ".join(f"`blocks.{b['name']}`" for b in info["blocks"])
    gh.answer(issue["number"], {"ok": True, "url": url, "package": f"{pub}/{name}", "version": ver},
              f"**Published {pub}/{name}@{ver}** with {blocks}. Its page is live in a minute or two: {url}\n\n```bash\nblocks pull {pub}/{name}@{ver}\n```")
    try:
        gh.dispatch_site()
    except Exception as e:                         # the next publish or push rebuilds it anyway
        print(f"could not start the site build: {e}")
    print(f"published {pub}/{name}@{ver}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
