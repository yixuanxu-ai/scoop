"""Build the registry's website: python site/build.py --data <registry checkout> --out _site

Pages follow pypi.org's layout (a package page with a pull command, a sidebar of links and details, the README, the blocks, the release
history and the files); the look follows https://yixuan.bot.nu/ (Archivo, flat grey surfaces, no shadows). Everything is static: search runs in the browser on api/index.json.
Untrusted text (everything a package brings) is escaped; READMEs are rendered with markdown and cleaned with nh3.
"""

import argparse
import datetime
import html
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "registry"))
import sop  # noqa: E402

SITE = "https://yixuanxu-ai.github.io/scoop/"
REPO = "https://github.com/yixuanxu-ai/scoop"
VANILLA = "https://yixuanxu-ai.github.io/vanilla/"
KEY_URL = "https://github.com/settings/tokens/new?scopes=gist,public_repo&amp;description=scoop"
e = html.escape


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


def page(title, body, root, desc="", wide_band=""):
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}</title>
<meta name="description" content="{e(desc or 'scoop: blocks for vanilla. Find, pull and share layers.')}">
<link rel="icon" href="{root}assets/icon.svg" type="image/svg+xml">
<link rel="preload" href="{root}assets/archivo.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{root}assets/style.css">
</head>
<body>
<header class="top">
  <a class="brand" href="{root}"><img src="{root}assets/vanilla-banner.png" alt="vanilla"><span>scoop</span></a>
  <form class="search" action="{root}search.html" role="search">
    <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15.5 14h-.79l-.28-.27A6.47 6.47 0 0 0 16 9.5 6.5 6.5 0 1 0 9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>
    <input name="q" type="search" placeholder="Search blocks" aria-label="Search blocks" autocomplete="off">
  </form>
  <nav class="links">
    <a href="{root}help.html">Help</a>
    <a href="{VANILLA}">vanilla</a>
    <a href="{root}login.html" class="login">Log in</a>
  </nav>
</header>
{wide_band}
<main class="wrap">
{body}
</main>
<footer class="foot">
  <div class="cols">
    <div><h4>Using scoop</h4><a href="{root}help.html#pull">Pull a package</a><a href="{root}help.html#make">Make a package</a><a href="{root}help.html#upload">Upload</a><a href="{root}help.html#rules">What a block may use</a></div>
    <div><h4>Account</h4><a href="{root}login.html">Log in</a><a href="{root}login.html#key">API keys</a></div>
    <div><h4>vanilla</h4><a href="{VANILLA}">Website</a><a href="{VANILLA}quickstart.html">Quickstart</a><a href="{VANILLA}models.html">Writing blocks</a></div>
    <div><h4>Registry</h4><a href="{REPO}">Source</a><a href="{REPO}/issues">Report a package</a><a href="{root}api/index.json">index.json</a></div>
  </div>
  <p class="fine"><img src="{root}assets/vanilla-banner.png" alt="vanilla" height="22"> scoop is vanilla's package manager. AGPL-3.0-or-later. Set in <a href="{root}assets/Archivo-OFL.txt">Archivo</a> (SIL OFL 1.1).</p>
</footer>
<script src="{root}assets/site.js"></script>
</body>
</html>
"""


def copy_box(cmd):
    return f'<div class="cmd"><code>{e(cmd)}</code><button class="copy" data-copy="{e(cmd)}" aria-label="Copy">Copy</button></div>'


def package_page(meta, ver, readme_html, root):
    pub, name = meta["publisher"], meta["name"]
    v = meta["versions"][ver]
    latest = meta["latest"]
    order = sorted(meta["versions"], key=sop.version_key, reverse=True)
    status = '<span class="badge ok">Latest version</span>' if ver == latest else \
        f'<a class="badge new" href="{root}p/{e(pub)}/{e(name)}/">Newer version available ({e(latest)})</a>' if \
        sop.version_key(latest) > sop.version_key(ver) else '<span class="badge pre">Pre-release</span>'
    band = f"""<section class="band">
  <div class="band-in">
    <div>
      <h1>{e(name)} <span class="ver">{e(ver)}</span></h1>
      {copy_box(f"scoop pull {pub}/{name}@{ver}")}
    </div>
    <div class="status">{status}<p>Released: {date(v["uploaded"])}</p></div>
  </div>
</section>
<section class="summary"><div class="band-in"><p>{e(v["description"])}</p></div></section>"""

    links = []
    for key, label in (("repo", "Repository"), ("whitepaper", "Whitepaper"), ("homepage", "Homepage")):
        if v.get(key):
            links.append(f'<a href="{e(v[key])}" rel="nofollow noopener ugc">{label}</a>')
    details = [("License", v.get("license") or "not given"), ("Author", v["author"])]
    if v.get("vanilla"):
        details.append(("Requires", f"vanilla {v['vanilla']}"))
    kw = "".join(f'<a class="kw" href="{root}search.html?q={e(k)}">{e(k)}</a>' for k in v.get("keywords", []))
    side = f"""<aside class="side">
  <h3>Navigation</h3>
  <nav class="tabsnav">
    <a href="#description" data-tab="description" class="on">Project description</a>
    <a href="#blocks" data-tab="blocks">Blocks <span class="n">{len(v["blocks"])}</span></a>
    <a href="#history" data-tab="history">Release history</a>
    <a href="#files" data-tab="files">Download files</a>
  </nav>
  {'<h3>Project links</h3><div class="plinks">' + "".join(links) + '</div>' if links else ''}
  <h3>Verified details</h3>
  <p class="note">The publisher is the GitHub account that uploaded it.</p>
  <p class="who"><img src="https://github.com/{e(pub)}.png?size=48" alt="" width="24" height="24" loading="lazy"> <a href="{root}user/{e(pub)}/">{e(pub)}</a></p>
  <h3>Unverified details</h3>
  <p class="note">The package says so; the registry did not check.</p>
  <dl>{"".join(f"<dt>{k}</dt><dd>{e(val)}</dd>" for k, val in details)}</dl>
  {'<h3>Keywords</h3><p>' + kw + '</p>' if kw else ''}
</aside>"""

    blocks = "".join(f"""<div class="block" id="block-{e(b["name"])}">
  <h3><code>scoop.{e(b["signature"])}</code></h3>
  <p class="from">in <code>{e(b["file"])}</code></p>
  {f'<pre class="doc">{e(b["doc"])}</pre>' if b["doc"] else '<p class="note">No docstring.</p>'}
</div>""" for b in v["blocks"])
    use = v["blocks"][0]
    example = f"""import vanilla.nn as nn
import vanilla.scoop as scoop       # after: scoop pull {pub}/{name}@{ver}

layer = scoop.{use["signature"].split("(")[0]}(...)"""
    history = "".join(f"""<li class="{'cur' if x == ver else ''}">
  <a href="{root}p/{e(pub)}/{e(name)}/{e(x)}/"><span class="hv">{e(x)}</span>{' <span class="badge pre">pre-release</span>' if sop.is_pre(x) else ''}
  <span class="hd">{date(meta["versions"][x]["uploaded"])}</span></a></li>""" for x in order)
    fname = os.path.basename(v["file"])
    files = f"""<table class="files"><thead><tr><th>File</th><th>Size</th><th>Uploaded</th></tr></thead>
<tbody><tr><td><a href="{root}{e(v["file"])}" download>{e(fname)}</a></td><td>{v["size"]:,} bytes</td><td>{date(v["uploaded"])}</td></tr></tbody></table>
<h3>Hashes</h3>
<table class="files"><tr><th>SHA256</th><td><code class="hash">{v["sha256"]}</code></td></tr></table>
<p class="note">scoop pull checks this hash, then checks the code again before installing it.</p>"""
    body = f"""<div class="pkg">
{side}
<div class="main">
  <section id="description" class="tab-pane on">
    <h2>Project description</h2>
    <div class="readme">{readme_html or '<p class="note">The author has not provided a project description.</p>'}</div>
  </section>
  <section id="blocks" class="tab-pane">
    <h2>Blocks</h2>
    <p>Use them in a vanilla model after pulling the package:</p>
    <pre><code>{e(example)}</code></pre>
    {blocks}
  </section>
  <section id="history" class="tab-pane">
    <h2>Release history</h2>
    <ol class="timeline">{history}</ol>
  </section>
  <section id="files" class="tab-pane">
    <h2>Download files</h2>
    {files}
  </section>
</div>
</div>"""
    return page(f"{name} {ver} · scoop", body, root, v["description"], band)


def build(data, out):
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
                with open(os.path.join(pk, pub, f)) as fh:
                    metas.append(json.load(fh))
    os.makedirs(os.path.join(out, "api"), exist_ok=True)
    index, n_blocks = [], 0
    for m in metas:
        pub, name = m["publisher"], m["name"]
        assert sop.PUBLISHER.fullmatch(pub) and sop.NAME.fullmatch(name), (pub, name)
        src = os.path.join(data, "files", pub, name)
        dst = os.path.join(out, "files", pub, name)
        os.makedirs(dst, exist_ok=True)
        for ver, v in m["versions"].items():
            assert v["file"] == f"files/{pub}/{name}/{name}-{ver}.sop"
            with open(os.path.join(src, f"{name}-{ver}.sop"), "rb") as fh:
                blob = fh.read()
            assert sop.sha256(blob) == v["sha256"], f"{pub}/{name}@{ver} does not match its hash"
            shutil.copyfile(os.path.join(src, f"{name}-{ver}.sop"), os.path.join(dst, f"{name}-{ver}.sop"))
            readme = ""
            if v.get("readme"):
                import io
                import zipfile
                readme = render_readme(zipfile.ZipFile(io.BytesIO(blob)).read("README.md").decode("utf-8", "replace"))
            html_ = package_page(m, ver, readme, "../../../../")
            os.makedirs(os.path.join(out, "p", pub, name, ver), exist_ok=True)
            with open(os.path.join(out, "p", pub, name, ver, "index.html"), "w") as fh:
                fh.write(html_)
            if ver == m["latest"]:
                with open(os.path.join(out, "p", pub, name, "index.html"), "w") as fh:
                    fh.write(html_.replace('"../../../../', '"../../../'))
        os.makedirs(os.path.join(out, "api", pub), exist_ok=True)
        with open(os.path.join(out, "api", pub, f"{name}.json"), "w") as fh:
            json.dump(m, fh, indent=1, sort_keys=True)
        lv = m["versions"][m["latest"]]
        updated = max(v["uploaded"] for v in m["versions"].values())
        index.append({"publisher": pub, "name": name, "latest": m["latest"], "description": lv["description"], "author": lv["author"],
                      "blocks": [b["name"] for b in lv["blocks"]], "keywords": lv.get("keywords", []), "updated": updated})
        n_blocks += len(lv["blocks"])
    index.sort(key=lambda r: r["updated"], reverse=True)
    with open(os.path.join(out, "api", "index.json"), "w") as fh:
        json.dump(index, fh, indent=1)

    def row(r, root):
        return f"""<a class="row" href="{root}p/{e(r["publisher"])}/{e(r["name"])}/">
  <span class="rn">{e(r["publisher"])}/<b>{e(r["name"])}</b> <span class="ver">{e(r["latest"])}</span></span>
  <span class="rd">{date(r["updated"])}</span>
  <span class="rs">{e(r["description"])}</span>
  <span class="rb">{" ".join(f"<code>{e(b)}</code>" for b in r["blocks"])}</span></a>"""

    pubs = sorted({r["publisher"] for r in index})
    hero = f"""<section class="hero">
  <div class="hero-in">
    <h1>Find, pull and share blocks for vanilla</h1>
    <p>Layers other people wrote, one command away: <code>scoop pull publisher/package</code>, then <code>scoop.ConvBlock(...)</code> in your model.</p>
    <form class="big-search" action="search.html" role="search">
      <input name="q" type="search" placeholder="Search blocks and packages" aria-label="Search" autofocus>
      <button type="submit">Search</button>
    </form>
    <p class="or">Or <a href="help.html#make">make and upload your own</a>.</p>
  </div>
</section>
<section class="stats"><div class="band-in">
  <p><b>{len(index):,}</b> packages</p><p><b>{n_blocks:,}</b> blocks</p><p><b>{len(pubs):,}</b> publishers</p>
</div></section>"""
    home = f"""<div class="two">
<section>
  <h2>Recently updated</h2>
  {"".join(row(r, "") for r in index[:20]) or '<p class="note">Nothing yet. <a href="help.html#make">Be the first.</a></p>'}
</section>
<section class="how">
  <h2>How scoop works</h2>
  <ol>
    <li><b>Pull</b> a package once: {copy_box("scoop pull yixuanxu-ai/conv-blocks")}</li>
    <li><b>Use</b> its blocks by name: <code>scoop.ConvBlock(3, 16)</code></li>
    <li><b>Share</b> your own: write a <code>scoop.nn.Block</code>, then <code>scoop build</code> and <code>scoop upload dist/</code></li>
  </ol>
  <p>scoop comes with vanilla: <code>pip install pyvanilla</code>. <a href="help.html">Read the help</a>.</p>
</section>
</div>"""
    write(out, "index.html", page("scoop · blocks for vanilla", home, "", wide_band=hero))
    search = """<h1 class="pt">Search</h1>
<form class="big-search inline" action="search.html" role="search"><input id="q" name="q" type="search" placeholder="Search blocks and packages"><button>Search</button></form>
<p id="count" class="note"></p>
<div id="hits"></div>
<noscript><p>Search needs JavaScript; every package is listed on the <a href="index.html">home page</a>.</p></noscript>"""
    write(out, "search.html", page("Search · scoop", search, ""))
    for pub in pubs:
        mine = [r for r in index if r["publisher"] == pub]
        body = f"""<div class="user"><img src="https://github.com/{e(pub)}.png?size=160" alt="" width="80" height="80">
<div><h1 class="pt">{e(pub)}</h1><p><a href="https://github.com/{e(pub)}" rel="nofollow noopener">github.com/{e(pub)}</a> · {len(mine)} package{'s' if len(mine) != 1 else ''}</p></div></div>
{"".join(row(r, "../../") for r in mine)}"""
        write(out, f"user/{pub}/index.html", page(f"{pub} · scoop", body, "../../"))
    with open(os.path.join(HERE, "help.html")) as fh:
        write(out, "help.html", page("Help · scoop", fh.read(), ""))
    with open(os.path.join(HERE, "login.html")) as fh:
        write(out, "login.html", page("Log in · scoop", fh.read().replace("{KEY_URL}", KEY_URL), ""))
    write(out, "404.html", page("Not found · scoop", '<h1 class="pt">Not found</h1><p>No page here. <a href="/scoop/">Back to scoop</a> or '
                                                      '<a href="/scoop/search.html">search</a>.</p>', "/scoop/"))
    open(os.path.join(out, ".nojekyll"), "w").close()
    print(f"{len(index)} packages, {n_blocks} blocks, in {out}")


def write(out, rel, text):
    p = os.path.join(out, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write(text)


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--data", required=True)
    a.add_argument("--out", default="_site")
    x = a.parse_args()
    build(x.data, x.out)
