"""Build the registry's website: python site/build.py --data <registry checkout> --out _site

A marketplace for blocks: a discover page (blocks of the day, top rated, trending, new, rising), search, a page per package (its
pictures on the left; name, publisher, rating and the pull command on the right; then the description, what's in the box, ratings and
reviews, the versions and the files) and a page per publisher (a GitHub user or organization: its name, bio and picture, as GitHub
has them). The look follows https://yixuan.bot.nu/ (Archivo, flat grey surfaces, no shadows). Everything is static: search and sorting
run in the browser on api/index.json.

Where the numbers come from: ratings are ratings/<publisher>/<package>.json (registry/rate.py), downloads are the daily snapshots
in stats/downloads.json (registry/stats.py), profiles are GitHub's public API, asked at build time when GITHUB_TOKEN is set.
Untrusted text (everything a package, a review or a profile brings) is escaped; READMEs are rendered with markdown and cleaned with nh3.
"""

import argparse
import datetime
import html
import io
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "registry"))
import blk  # noqa: E402

SITE = "https://blocks.yixuan.bot.nu/"
REPO = "https://github.com/yixuanxu-ai/blocks"
VANILLA = "https://yixuanxu-ai.github.io/vanilla/"
KEY_URL = "/account.html#keys"
DAILY = 4                       # blocks of the day
SHELF = 6                       # packages per list on the discover page
e = html.escape


# -- numbers ---------------------------------------------------------------------------------------------------------------------
def score(avg, n, prior=3.0, weight=5):
    """The rating a list is sorted by: the average pulled toward 3 stars until there are enough ratings (a Bayesian average),
    so one 5-star rating does not top a hundred 4.8s."""
    return (prior * weight + avg * n) / (weight + n) if n else 0.0


def downloads(stats, key):
    """(all time, last 7 days, the 7 days before) from the daily snapshots."""
    days = sorted(stats.get("days", {}))
    if not days:
        return 0, 0, 0

    def at(i):
        return stats["days"][days[i]].get(key, 0) if -len(days) <= i < len(days) else 0
    now = at(-1)
    week = now - (at(-8) if len(days) >= 8 else at(0) if len(days) > 1 else 0)
    before = (at(-8) - at(-15)) if len(days) >= 15 else (at(-8) - at(0)) if len(days) >= 9 else 0
    return now, max(week, 0), max(before, 0)


def fnv(s):
    h = 0x811C9DC5
    for b in s.encode():
        h = ((h ^ b) * 0x01000193) & 0xFFFFFFFF
    return h


def mulberry(seed):
    """A small seeded generator; site.js has the same one, so the browser picks the same blocks of the day."""
    state = seed & 0xFFFFFFFF

    def nxt():
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = state
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t ^= (t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296
    return nxt


def daily(rows, day, k=DAILY):
    """The blocks of the day: k packages picked at random, the same for everyone on that (UTC) day. Packages are taken in name order,
    then shuffled with the day as the seed."""
    pool = sorted(rows, key=lambda r: r["id"])
    rnd = mulberry(fnv(day))
    for i in range(len(pool) - 1, 0, -1):
        j = int(rnd() * (i + 1))
        pool[i], pool[j] = pool[j], pool[i]
    return pool[:k]


# -- GitHub profiles -------------------------------------------------------------------------------------------------------------
def profile(login, token):
    """A publisher's public GitHub profile (name, bio, picture...), or a bare one without a token or when GitHub does not answer."""
    p = {"login": login, "type": "User", "name": None, "bio": None, "avatar": f"https://github.com/{login}.png", "blog": None,
         "location": None, "company": None, "since": None}
    if not token:
        return p
    hdr = {"Accept": "application/vnd.github+json", "User-Agent": "blocks-registry-site", "Authorization": f"Bearer {token}"}
    try:
        with urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/users/{login}", headers=hdr), timeout=20) as r:
            u = json.loads(r.read(1 << 20))
        if u.get("type") == "Organization":
            with urllib.request.urlopen(urllib.request.Request(f"https://api.github.com/orgs/{login}", headers=hdr), timeout=20) as r:
                o = json.loads(r.read(1 << 20))
            u["bio"] = o.get("description")
    except (urllib.error.URLError, OSError, ValueError) as ex:
        print(f"no profile for {login}: {ex}")
        return p
    av = u.get("avatar_url") or ""
    blog = (u.get("blog") or "").strip()
    if blog and not re.match(r"https?://", blog):
        blog = "https://" + blog
    p.update({"type": u.get("type") or "User", "name": (u.get("name") or "")[:100] or None, "bio": (u.get("bio") or "")[:300] or None,
              "avatar": av if av.startswith("https://avatars.githubusercontent.com/") else p["avatar"],
              "blog": blog if re.fullmatch(r"https?://[^\s\"'<>]{1,200}", blog) else None, "location": (u.get("location") or "")[:80] or None,
              "company": (u.get("company") or "")[:80] or None, "since": (u.get("created_at") or "")[:4] or None})
    return p


def avatar(p, size):
    a = p["avatar"]
    if a.startswith("/"):                                  # the registry's own pictures (or its letter avatars)
        return a
    return a + ("&" if "?" in a else "?") + f"s={size * 2}" if "avatars.githubusercontent.com" in a else a + f"?size={size * 2}"


# -- pieces ----------------------------------------------------------------------------------------------------------------------
def render_readme(text):
    try:
        import markdown
        import nh3
    except ImportError:                                    # local preview without the two packages
        return f"<pre>{e(text)}</pre>"
    body = markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists"])
    tags = {"h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "a", "img", "ul", "ol", "li", "pre", "code", "blockquote", "em", "strong",
            "del", "table", "thead", "tbody", "tr", "th", "td", "sup", "sub", "kbd", "details", "summary"}
    return nh3.clean(body, tags=tags, attributes={"a": {"href", "title"}, "img": {"src", "alt", "title", "width", "height"},
                                                  "th": {"align"}, "td": {"align"}, "code": {"class"}},
                     url_schemes={"http", "https", "mailto"}, link_rel="nofollow noopener ugc")


def date(iso):
    return datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").strftime("%b %-d, %Y")


def count(n):
    return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e4 else f"{n:,}"


def stars(avg, cls="stars"):
    """Five stars, filled to the average (by a clipped overlay, so 4.3 shows as 4.3)."""
    pct = max(0.0, min(5.0, avg)) / 5 * 100
    return (f'<span class="{cls}" role="img" aria-label="{avg:.1f} out of 5 stars">'
            f'<span class="s-fg" style="width:{pct:.0f}%"></span></span>')


def logo(r, root, size=56):
    """The package's logo; without one, a tile with its first letter."""
    if r.get("logo"):
        return f'<img class="logo" src="{root}{e(r["logo"])}" alt="" width="{size}" height="{size}" loading="lazy">'
    return f'<span class="logo none" style="--h:{fnv(r["id"]) % 360}" aria-hidden="true">{e(r["name"][:1].upper())}</span>'


def card(r, root):
    """A package in a list: logo on the left; name, publisher, description, rating and downloads on the right."""
    rate = (f'{stars(r["rating"])} <span class="n">{r["rating"]:.1f} ({r["ratings"]})</span>' if r["ratings"] else '<span class="n">No ratings yet</span>')
    return f"""<a class="card" href="{root}p/{e(r["publisher"])}/{e(r["name"])}/">
  {logo(r, root)}
  <span class="ci">
    <span class="cn"><b>{e(r["name"])}</b> <span class="ver">{e(r["latest"])}</span></span>
    <span class="cp">{e(r["publisher"])}</span>
    <span class="cs">{e(r["description"])}</span>
    <span class="cm">{rate} <span class="n">· {count(r["downloads"])} download{'s' if r["downloads"] != 1 else ''}</span></span>
  </span></a>"""


def copy_box(cmd):
    return f'<div class="cmd"><code>{e(cmd)}</code><button class="copy" data-copy="{e(cmd)}" aria-label="Copy">Copy</button></div>'


def rate_url(pub, name, n):
    body = f"<!-- blocks:rate -->\nstars: {n}\nreview:\n"
    return f"{REPO}/issues/new?" + urllib.parse.urlencode({"title": f"rate {pub}/{name}", "body": body})


def page(title, body, root, desc="", wide_band=""):
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(desc or 'blocks: layers for vanilla. Discover, pull and share them.')}">
<link rel="icon" href="{root}assets/icon.svg" type="image/svg+xml">
<link rel="preload" href="{root}assets/archivo.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{root}assets/style.css">
</head>
<body>
<header class="top">
  <a class="brand" href="{root}"><img src="{root}assets/vanilla-banner.png" alt="vanilla"></a>
  <form class="search" action="{root}search.html" role="search">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>
    <input name="q" type="search" placeholder="Search blocks" aria-label="Search blocks" autocomplete="off">
  </form>
  <nav class="links">
    <a href="{root}">Discover</a>
    <a href="{root}help.html">Help</a>
    <a href="{VANILLA}">vanilla</a>
    <a href="{root}login.html" class="login" id="me">Log in</a>
  </nav>
</header>
{wide_band}
<main class="wrap">
{body}
</main>
<footer class="foot">
  <div class="cols">
    <div><h4>Using blocks</h4><a href="{root}help.html#pull">Pull a package</a><a href="{root}help.html#make">Make a package</a><a href="{root}help.html#upload">Upload</a><a href="{root}help.html#update">Update a package</a><a href="{root}help.html#rules">What a block may use</a></div>
    <div><h4>Account</h4><a href="{root}signup.html">Sign up</a><a href="{root}login.html">Log in</a><a href="{root}account.html">Your account and API keys</a><a href="{root}help.html#orgs">Organizations</a></div>
    <div><h4>vanilla</h4><a href="{VANILLA}">Website</a><a href="{VANILLA}quickstart.html">Quickstart</a><a href="{VANILLA}models.html">Writing blocks</a></div>
    <div><h4>Registry</h4><a href="{REPO}">Source</a><a href="{REPO}/issues">Report a package</a><a href="{root}api/index.json">index.json</a><a href="{root}help.html#rate">Ratings</a></div>
  </div>
  <p class="fine"><img src="{root}assets/vanilla-banner.png" alt="vanilla" height="22"> blocks is vanilla's package manager. AGPL-3.0-or-later. Set in <a href="{root}assets/Archivo-OFL.txt">Archivo</a> (SIL OFL 1.1).</p>
</footer>
<script src="{root}assets/site.js"></script>
</body>
</html>
"""


# -- the package page ------------------------------------------------------------------------------------------------------------
def package_page(meta, ver, readme_html, root, row, prof, reviews, zfiles):
    pub, name = meta["publisher"], meta["name"]
    v = meta["versions"][ver]
    latest = meta["latest"]
    order = sorted(meta["versions"], key=blk.version_key, reverse=True)
    status = '<span class="badge ok">Latest version</span>' if ver == latest else \
        f'<a class="badge new" href="{root}p/{e(pub)}/{e(name)}/">Newer version available ({e(latest)})</a>' if \
        blk.version_key(latest) > blk.version_key(ver) else '<span class="badge pre">Pre-release</span>'

    # left: the pictures (the first one large, the rest as thumbnails that swap in)
    pics = [p["file"] for p in v.get("images", [])]
    big = pics[0] if pics else None
    if big:
        thumbs = "".join(f'<button class="thumb{" on" if i == 0 else ""}" data-src="{root}{e(p)}" aria-label="Picture {i + 1}">'
                         f'<img src="{root}{e(p)}" alt="" loading="lazy"></button>' for i, p in enumerate(pics)) if len(pics) > 1 else ""
        gallery = f"""<div class="gallery"><div class="shot"><img id="shot" src="{root}{e(big)}" alt="{e(name)}: picture 1"></div>
  {f'<div class="thumbs">{thumbs}</div>' if thumbs else ''}</div>"""
    else:
        gallery = f'<div class="gallery"><div class="shot empty">{logo(row, root, 160)}</div></div>'

    # right: name, publisher, rating, downloads, the pull command
    who = prof.get("name") or pub
    org = ' <span class="tag">Organization</span>' if prof["type"] == "Organization" else ""
    by = f'<a class="by" href="{root}user/{e(pub)}/"><img src="{e(avatar(prof, 24))}" alt="" width="24" height="24" loading="lazy"> {e(who)}</a>{org}'
    if v.get("uploader"):
        by += f' <span class="n">uploaded by <a href="{root}user/{e(v["uploader"])}/">{e(v["uploader"])}</a></span>'
    rating = (f'<a class="rating" href="#ratings">{stars(row["rating"], "stars big")} <b>{row["rating"]:.1f}</b> '
              f'<span class="n">({row["ratings"]} rating{"s" if row["ratings"] != 1 else ""})</span></a>' if row["ratings"]
              else '<a class="rating" href="#ratings"><span class="n">No ratings yet. Be the first.</span></a>')
    links = []
    for key, label in (("repo", "Repository"), ("homepage", "Homepage"), ("whitepaper", "Whitepaper")):
        if v.get(key):
            links.append(f'<a class="btn ghost" href="{e(v[key])}" rel="nofollow noopener ugc">{label}</a>')
    head = f"""<section class="ptop">
  {gallery}
  <div class="pinfo">
    <div class="ph">{logo(row, root, 64)}<div><h1>{e(name)} <span class="ver">{e(ver)}</span></h1><p class="who">{by}</p></div></div>
    <p class="pm">{rating} <span class="n">· {count(row["downloads"])} download{'s' if row["downloads"] != 1 else ''} · {len(v["blocks"])} block{'s' if len(v["blocks"]) != 1 else ''}</span></p>
    <p class="pd">{e(v["description"])}</p>
    {copy_box(f"blocks pull {pub}/{name}@{ver}")}
    <div class="acts"><a class="btn" href="#ratings">Rate it</a>{"".join(links)}</div>
    <p class="status">{status} <span class="n">Released {date(v["uploaded"])}</span></p>
  </div>
</section>"""

    nav = """<nav class="pnav"><a href="#description">Description</a><a href="#box">What's in the box</a><a href="#ratings">Ratings</a>
<a href="#history">Versions</a><a href="#files">Files</a></nav>"""

    # what's in the box: the blocks, the files, the details
    use = v["blocks"][0]
    example = f"""import vanilla.nn as nn
import vanilla.blocks as blocks       # after: blocks pull {pub}/{name}@{ver}

layer = blocks.{use["signature"].split("(")[0]}(...)"""
    blocks_html = "".join(f"""<div class="block" id="block-{e(b["name"])}">
  <h3><code>blocks.{e(b["signature"])}</code></h3>
  <p class="from">in <code>{e(b["file"])}</code></p>
  {f'<pre class="doc">{e(b["doc"])}</pre>' if b["doc"] else '<p class="note">No docstring.</p>'}
</div>""" for b in v["blocks"])
    inbox = "".join(f"<li><code>{e(n)}</code> <span class=\"n\">{size:,} bytes</span></li>" for n, size in zfiles if n != "sop.json")
    details = [("License", v.get("license") or "not given"), ("Author", v["author"]), ("Requires", f"vanilla {v['vanilla']}" if v.get("vanilla") else "any vanilla"),
               ("Package", f"{v['size']:,} bytes")]
    kw = "".join(f'<a class="kw" href="{root}search.html?q={urllib.parse.quote(k)}">{e(k)}</a>' for k in v.get("keywords", []))
    box = f"""<section id="box">
  <h2>What's in the box</h2>
  <div class="boxgrid">
    <div>
      <h3 class="sub">{len(v["blocks"])} block{'s' if len(v["blocks"]) != 1 else ''}</h3>
      {blocks_html}
      <p>Use them in a vanilla model after pulling the package:</p>
      <pre><code>{e(example)}</code></pre>
    </div>
    <aside>
      <h3 class="sub">Files</h3>
      <ul class="flist">{inbox}</ul>
      <h3 class="sub">Details</h3>
      <dl>{"".join(f"<dt>{k}</dt><dd>{e(val)}</dd>" for k, val in details)}</dl>
      <p class="note">The publisher is checked by the registry (the account or organization that published it); the rest is what
      the package says.</p>
      {'<h3 class="sub">Keywords</h3><p>' + kw + '</p>' if kw else ''}
    </aside>
  </div>
</section>"""

    # ratings: the spread, a way to give one, the reviews
    spread = [sum(1 for r in reviews if r["stars"] == s) for s in range(5, 0, -1)]
    most = max(spread) or 1
    bars = "".join(f'<div class="bar"><span>{s}</span><span class="track"><span style="width:{n / most * 100:.0f}%"></span></span><span class="n">{n}</span></div>'
                   for s, n in zip(range(5, 0, -1), spread))
    give = "".join(f'<button type="button" class="star-btn" data-n="{n}" title="{n} star{"s" if n != 1 else ""}" '
                   f'aria-label="Rate it {n} star{"s" if n != 1 else ""}"></button>' for n in range(1, 6))
    said = [r for r in reviews if r["review"]]
    said.sort(key=lambda r: r["at"], reverse=True)
    rlist = "".join(f"""<article class="review"><header><img src="{root}avatars/{e(r["login"])}" alt="" width="24" height="24" loading="lazy">
  <a href="{root}user/{e(r["login"])}/">{e(r["login"])}</a> {stars(r["stars"])} <span class="n">{date(r["at"])} · on {e(r["version"])}</span></header>
  <p>{e(r["review"])}</p></article>""" for r in said[:50])
    ratings = f"""<section id="ratings">
  <h2>Ratings and reviews</h2>
  <div class="rgrid">
    <div class="rsum">
      <p class="avg">{f'{row["rating"]:.1f}' if row["ratings"] else '–'}</p>
      {stars(row["rating"], "stars big")}
      <p class="n">{row["ratings"]} rating{'s' if row["ratings"] != 1 else ''}</p>
      <div class="bars">{bars}</div>
    </div>
    <div class="rgive">
      <h3 class="sub">Rate it</h3>
      <form id="rate-form" data-package="{e(pub)}/{e(name)}">
        <div class="give">{give}</div>
        <textarea name="review" maxlength="1000" rows="3" placeholder="A review (optional)" aria-label="Review"></textarea>
        <div class="rate-row"><button class="btn" type="submit">Post rating</button><button class="btn ghost" type="button" id="rate-undo" hidden>Take mine back</button>
        <span id="rate-msg" class="note" role="status"></span></div>
      </form>
      <p class="note">One rating per account: rating again replaces yours. Publishers do not rate their own packages. You need to
      <a href="{root}login.html">log in</a>. From a terminal:</p>
      {copy_box(f'blocks rate {pub}/{name} 5 -m "Works well."')}
    </div>
  </div>
  {rlist or '<p class="note">No reviews yet.</p>'}
</section>"""

    history = "".join(f"""<li class="{'cur' if x == ver else ''}">
  <a href="{root}p/{e(pub)}/{e(name)}/{e(x)}/"><span class="hv">{e(x)}</span>{' <span class="badge pre">pre-release</span>' if blk.is_pre(x) else ''}
  <span class="hd">{date(meta["versions"][x]["uploaded"])}</span></a></li>""" for x in order)
    fname = os.path.basename(v["file"])
    files = f"""<table class="files"><thead><tr><th>File</th><th>Size</th><th>Uploaded</th></tr></thead>
<tbody><tr><td><a href="{root}{e(v["file"])}" download>{e(fname)}</a></td><td>{v["size"]:,} bytes</td><td>{date(v["uploaded"])}</td></tr></tbody></table>
<h3 class="sub">Hashes</h3>
<table class="files"><tr><th>SHA256</th><td><code class="hash">{v["sha256"]}</code></td></tr></table>
<p class="note">blocks pull checks this hash, then checks the code again before installing it.</p>"""
    body = f"""{head}
{nav}
<section id="description">
  <h2>Description</h2>
  <div class="readme">{readme_html or '<p class="note">The publisher has not written a description.</p>'}</div>
</section>
{box}
{ratings}
<section id="history">
  <h2>Versions</h2>
  <p class="note">A publisher updates a package by publishing a new version; <code>blocks update</code> pulls it.</p>
  <ol class="timeline">{history}</ol>
</section>
<section id="files">
  <h2>Files</h2>
  {files}
</section>"""
    return page(f"{name} {ver} · blocks", body, root, v["description"])


# -- the discover, search and publisher pages ---------------------------------------------------------------------------------
def lists_of(index, today):
    """The discover page's lists, sorted."""
    def recent(iso, days):
        return datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ") >= datetime.datetime.strptime(today, "%Y-%m-%d") - datetime.timedelta(days=days)
    return {
        "top": sorted(index, key=lambda r: (-r["score"], -r["downloads"], r["id"])),
        "trending": sorted(index, key=lambda r: (-r["week"], -r["score"], r["id"])),
        "new": sorted(index, key=lambda r: (r["first"], r["id"]), reverse=True),
        "rising": sorted([r for r in index if recent(r["first"], 60)], key=lambda r: (-(r["week"] - r["before"]), -r["week"], -r["score"], r["id"])),
        "updated": sorted(index, key=lambda r: (r["updated"], r["id"]), reverse=True),
    }


def discover_page(index, lists, today, root):
    n_blocks = sum(len(r["blocks"]) for r in index)
    pubs = {r["publisher"] for r in index}
    hero = f"""<section class="hero">
  <div class="hero-in">
    <h1>Blocks for vanilla</h1>
    <p>Layers other people wrote, one command away: <code>blocks pull publisher/package</code>, then <code>blocks.ConvBlock(...)</code> in your model.</p>
    <form class="big-search" action="{root}search.html" role="search">
      <input name="q" type="search" placeholder="Search blocks and packages" aria-label="Search">
      <button type="submit">Search</button>
    </form>
    <p class="stats-line"><b>{len(index):,}</b> packages · <b>{n_blocks:,}</b> blocks · <b>{len(pubs):,}</b> publishers ·
      <a href="{root}help.html#make">make your own</a></p>
  </div>
</section>"""
    picks = daily(index, today)
    day_html = f"""<section class="shelf daily" id="daily" data-day="{today}" data-k="{DAILY}">
  <div class="sh"><h2>Blocks of the day</h2><p class="note">Picked at random every day, the same for everyone. <span id="daily-date">{e(datetime.datetime.strptime(today, "%Y-%m-%d").strftime("%A, %B %-d"))}</span></p></div>
  <div class="cards" id="daily-cards">{"".join(card(r, root) for r in picks)}</div>
</section>""" if index else ""
    shelves = ""
    for key, title, note in (("top", "Top rated", "The best rated, with enough ratings to trust."),
                             ("trending", "Trending", "The most downloaded in the last 7 days."),
                             ("new", "New", "Published for the first time most recently."),
                             ("rising", "Rising", "Packages from the last 60 days, gaining downloads fastest."),
                             ("updated", "Recently updated", "A new version, most recently.")):
        lst = lists[key][:SHELF]
        if not lst:
            continue
        shelves += f"""<section class="shelf" id="{key}">
  <div class="sh"><h2>{title}</h2><p class="note">{note}</p><a class="more" href="{root}search.html?sort={key}">See all</a></div>
  <div class="cards">{"".join(card(r, root) for r in lst)}</div>
</section>"""
    home = (day_html + shelves) if index else f'<p class="note">Nothing yet. <a href="{root}help.html#make">Be the first to publish a package.</a></p>'
    home += f"""<section class="how">
  <h2>How blocks works</h2>
  <ol>
    <li><b>Pull</b> a package once: {copy_box("blocks pull yixuanxu-ai/conv-blocks")}</li>
    <li><b>Use</b> its blocks by name: <code>blocks.ConvBlock(3, 16)</code>. <code>blocks update</code> gets new versions.</li>
    <li><b>Share</b> your own, as yourself or your organization: <a href="{root}signup.html">sign up</a>, write a <code>blocks.nn.Block</code>, then
      <code>blocks build</code> and <code>blocks upload dist/</code></li>
  </ol>
  <p>blocks comes with vanilla: <code>pip install pyvanilla</code>. <a href="{root}help.html">Read the help</a>.</p>
</section>"""
    return page("blocks · discover blocks for vanilla", home, root, wide_band=hero)


def search_page(root):
    search = f"""<h1 class="pt">Search</h1>
<form class="big-search inline" action="{root}search.html" role="search"><input id="q" name="q" type="search" placeholder="Search blocks and packages">
<select id="sort" name="sort" aria-label="Sort by"><option value="">Best match</option><option value="top">Top rated</option><option value="trending">Trending</option>
<option value="downloads">Most downloaded</option><option value="new">New</option><option value="rising">Rising</option><option value="updated">Recently updated</option></select>
<button>Search</button></form>
<p id="count" class="note"></p>
<div id="hits" class="cards wide"></div>
<noscript><p>Search needs JavaScript; the <a href="{root}">discover page</a> lists packages without it.</p></noscript>"""
    return page("Search · blocks", search, root)


def profile_page(p, mine, root, fresh=False, members=None, orgs=None):
    """A publisher's page: a user's or organization's name, bio and picture, its packages, and its members or organizations."""
    pub = p["login"]
    mine = sorted(mine, key=lambda r: (-r["downloads"], r["name"]))
    rated = [r for r in mine if r["ratings"]]
    avg = sum(r["rating"] * r["ratings"] for r in rated) / max(1, sum(r["ratings"] for r in rated))
    facts = [x for x in (e(p["location"]) if p.get("location") else None, e(p["company"]) if p.get("company") else None,
                         f'<a href="{e(p["blog"])}" rel="nofollow noopener ugc">{e(re.sub(r"^https?://", "", p["blog"]))}</a>' if p.get("blog") else None,
                         f"joined in {e(p['since'])}" if p.get("since") else None) if x]
    people = ""
    if members:
        people = '<h2>Members</h2><div class="people">' + "".join(
            f'<a class="person" href="{root}user/{e(m["name"])}/"><img src="{e(m["avatar_url"])}" alt="" width="40" height="40" loading="lazy">'
            f'<span><b>{e(m["display"] or m["name"])}</b> <span class="n">@{e(m["name"])}{" · owner" if m["role"] == "owner" else ""}</span></span></a>'
            for m in members) + "</div>"
    if orgs:
        people = '<h2>Organizations</h2><div class="people">' + "".join(
            f'<a class="person" href="{root}user/{e(o["name"])}/"><img src="{e(o["avatar_url"])}" alt="" width="40" height="40" loading="lazy">'
            f'<span><b>{e(o["display"] or o["name"])}</b> <span class="n">@{e(o["name"])}</span></span></a>' for o in orgs) + "</div>"
    body = f"""<section class="profile">
  <img class="pfp" src="{e(avatar(p, 112))}" alt="" width="112" height="112">
  <div>
    <h1 class="pt">{e(p["name"] or pub)}{' <span class="tag">Organization</span>' if p["type"] == "Organization" else ''}</h1>
    <p class="handle">@{e(pub)}</p>
    {f'<p class="bio">{e(p["bio"])}</p>' if p.get("bio") else ''}
    <p class="facts">{" · ".join(facts)}</p>
  </div>
  <dl class="pstats"><div><dt>Packages</dt><dd>{len(mine)}</dd></div><div><dt>Downloads</dt><dd>{count(sum(r["downloads"] for r in mine))}</dd></div>
    <div><dt>Rating</dt><dd>{f"{avg:.1f}" if rated else "–"}</dd></div></dl>
</section>
<h2>Packages</h2>
<div class="cards wide">{"".join(card(r, root) for r in mine) or '<p class="note">No packages yet.</p>'}</div>
{people}"""
    return page(f"{p['name'] or pub} · blocks", body, root, p.get("bio") or f"{pub}'s packages on blocks")


# -- the site --------------------------------------------------------------------------------------------------------------------
def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def build(data, out, token=None, today=None):
    today = today or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    if os.path.isdir(out):
        shutil.rmtree(out)
    shutil.copytree(os.path.join(HERE, "assets"), os.path.join(out, "assets"))
    metas = []
    pk = os.path.join(data, "packages")
    for pub in sorted(os.listdir(pk)) if os.path.isdir(pk) else []:
        if not os.path.isdir(os.path.join(pk, pub)):           # packages/.keep
            continue
        for f in sorted(os.listdir(os.path.join(pk, pub))):
            if f.endswith(".json"):
                metas.append(read_json(os.path.join(pk, pub, f), None))
    stats = read_json(os.path.join(data, "stats", "downloads.json"), {"days": {}})
    os.makedirs(os.path.join(out, "api"), exist_ok=True)
    profiles = {}
    index, rows, n_blocks = [], {}, 0
    for m in metas:
        pub, name = m["publisher"], m["name"]
        assert blk.PUBLISHER.fullmatch(pub) and blk.NAME.fullmatch(name), (pub, name)
        if pub not in profiles:
            profiles[pub] = profile(pub, token)
        ratings = read_json(os.path.join(data, "ratings", pub, f"{name}.json"), {})
        reviews = [dict(r, login=k) for k, r in sorted(ratings.items()) if isinstance(r, dict) and r.get("stars") in (1, 2, 3, 4, 5)]
        avg = sum(r["stars"] for r in reviews) / len(reviews) if reviews else 0.0
        total, week, before = downloads(stats, f"{pub}/{name}")
        lv = m["versions"][m["latest"]]
        updated = max(v["uploaded"] for v in m["versions"].values())
        first = m.get("first") or min(v["uploaded"] for v in m["versions"].values())
        row = {"id": f"{pub}/{name}", "publisher": pub, "name": name, "latest": m["latest"], "description": lv["description"], "author": lv["author"],
               "blocks": [b["name"] for b in lv["blocks"]], "keywords": lv.get("keywords", []), "updated": updated, "first": first,
               "logo": (lv.get("logo") or {}).get("file"), "rating": round(avg, 2), "ratings": len(reviews), "score": round(score(avg, len(reviews)), 4),
               "downloads": total, "week": week, "before": before, "org": profiles[pub]["type"] == "Organization"}
        rows[row["id"]] = row
        index.append(row)
        n_blocks += len(lv["blocks"])

        src = os.path.join(data, "files", pub, name)
        dst = os.path.join(out, "files", pub, name)
        os.makedirs(dst, exist_ok=True)
        for ver, v in m["versions"].items():
            assert re.fullmatch(rf"files/{re.escape(pub)}/{re.escape(name)}/{re.escape(name)}-{re.escape(ver)}\.(blk|sop)", v["file"]), v["file"]
            with open(os.path.join(data, v["file"]), "rb") as fh:
                b = fh.read()
            assert blk.sha256(b) == v["sha256"], f"{pub}/{name}@{ver} does not match its hash"
            shutil.copyfile(os.path.join(data, v["file"]), os.path.join(out, v["file"]))
            for pic in ([v["logo"]] if v.get("logo") else []) + v.get("images", []):
                assert re.fullmatch(rf"media/{re.escape(pub)}/{re.escape(name)}/{re.escape(ver)}/(logo|image-[1-6])\.(png|jpg|webp)", pic["file"]), pic
                os.makedirs(os.path.dirname(os.path.join(out, pic["file"])), exist_ok=True)
                shutil.copyfile(os.path.join(data, pic["file"]), os.path.join(out, pic["file"]))
            z = zipfile.ZipFile(io.BytesIO(b))
            zfiles = [(i.filename, i.file_size) for i in z.infolist()]
            readme = render_readme(z.read("README.md").decode("utf-8", "replace")) if v.get("readme") else ""
            html_ = package_page(m, ver, readme, "../../../../", row, profiles[pub], reviews, zfiles)
            write(out, f"p/{pub}/{name}/{ver}/index.html", html_)
            if ver == m["latest"]:
                write(out, f"p/{pub}/{name}/index.html", html_.replace('"../../../../', '"../../../'))
        os.makedirs(os.path.join(out, "api", pub), exist_ok=True)
        with open(os.path.join(out, "api", pub, f"{name}.json"), "w") as fh:
            json.dump(m, fh, indent=1, sort_keys=True)

    lists = lists_of(index, today)
    index.sort(key=lambda r: r["updated"], reverse=True)
    with open(os.path.join(out, "api", "index.json"), "w") as fh:
        json.dump(index, fh, indent=1)
    pubs = sorted({r["publisher"] for r in index})

    write(out, "index.html", discover_page(index, lists, today, ""))
    write(out, "search.html", search_page(""))
    for pub in pubs:
        mine = [r for r in index if r["publisher"] == pub]
        write(out, f"user/{pub}/index.html", profile_page(profiles[pub], mine, "../../", fresh=bool(token)))
    with open(os.path.join(HERE, "help.html")) as fh:
        write(out, "help.html", page("Help · blocks", fh.read(), ""))
    with open(os.path.join(HERE, "login.html")) as fh:
        write(out, "login.html", page("Log in · blocks", fh.read().replace("{KEY_URL}", KEY_URL), ""))
    write(out, "404.html", page("Not found · blocks", '<h1 class="pt">Not found</h1><p>No page here. <a href="/blocks/">Back to blocks</a> or '
                                                       '<a href="/blocks/search.html">search</a>.</p>', "/blocks/"))
    open(os.path.join(out, ".nojekyll"), "w").close()
    print(f"{len(index)} packages, {n_blocks} blocks, {len(pubs)} publishers, in {out}")


def write(out, rel, text):
    p = os.path.join(out, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--data", required=True)
    a.add_argument("--out", default="_site")
    a.add_argument("--today", default=None, help="the day the blocks of the day are picked for (YYYY-MM-DD; default today, UTC)")
    x = a.parse_args()
    build(x.data, x.out, os.environ.get("GITHUB_TOKEN"), x.today)
