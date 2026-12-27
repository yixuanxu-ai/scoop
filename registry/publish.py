"""Publish one upload. Run by .github/workflows/publish.yml when an issue is opened.

`scoop upload` stores the .sop in a secret gist of the uploader and opens an issue titled `publish <user>/<package>@<version>` whose body
holds a JSON request. This checks, in order:

  1. the issue was opened by the publisher named in the title (packages live under their uploader's GitHub name),
  2. the gist belongs to that same user, and holds exactly the bytes the request names (size and SHA-256),
  3. the .sop is well formed and its code passes the same check `scoop build` runs (registry/sop.py; the code is never run),
  4. the version is new: a published version never changes.

Then it adds the file to the `registry` branch, answers on the issue and closes it. Untrusted text (the issue, the gist) only ever goes
through this script, never into a shell command.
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
import sop  # noqa: E402

MARK = "<!-- scoop:upload -->"
RESULT = "<!-- scoop:result "
SITE = os.environ.get("SCOOP_SITE", "https://yixuanxu-ai.github.io/scoop/")


class Refused(Exception):
    def __init__(self, error, why=None, fix=None):
        super().__init__(error)
        self.error, self.why, self.fix = error, why, fix


class GitHub:
    def __init__(self, token, repo, api="https://api.github.com"):
        self.token, self.repo, self.api = token, repo, api

    def call(self, method, path, body=None, token=True):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "scoop-registry", "X-GitHub-Api-Version": "2022-11-28",
                   "Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.api + path, method=method, data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read(sop.MAX_SOP * 2 + 65536)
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
                    raise Refused("the upload's gist does not exist.", "it was deleted before the registry read it.", "run scoop upload again.") from None
                if e.code not in (403, 429) or attempt == 3:
                    raise
                time.sleep(20 * (attempt + 1))

    def raw(self, url):
        if not re.fullmatch(r"https://gist\.githubusercontent\.com/[\w./-]+", url):
            raise Refused("the gist's file is not on gist.githubusercontent.com.")
        req = urllib.request.Request(url, headers={"User-Agent": "scoop-registry"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read(sop.MAX_SOP * 2 + 16)

    def answer(self, number, result, text):
        self.call("POST", f"/repos/{self.repo}/issues/{number}/comments", {"body": f"{RESULT}{json.dumps(result)} -->\n{text}"})
        self.call("PATCH", f"/repos/{self.repo}/issues/{number}", {"state": "closed", "state_reason": "completed" if result["ok"] else "not_planned",
                                                                    "labels": ["published" if result["ok"] else "refused"]})

    def dispatch_site(self):
        self.call("POST", f"/repos/{self.repo}/actions/workflows/site.yml/dispatches", {"ref": "main"})


def read_request(issue):
    """The publisher, package, version and request from an upload issue; None if the issue is not an upload."""
    m = re.fullmatch(r"publish ([A-Za-z0-9-]+)/([a-z0-9-]+)@([0-9a-z.]+)", (issue.get("title") or "").strip())
    body = issue.get("body") or ""
    if not m:
        if MARK in body:
            raise Refused("the issue's title is not `publish <user>/<package>@<version>`.", None, "upload with scoop upload, which writes it.")
        return None
    pub, name, ver = m.group(1).lower(), m.group(2), m.group(3)
    user = issue.get("user") or {}
    if user.get("type") != "User":
        raise Refused("uploads come from user accounts.")
    if user.get("login", "").lower() != pub:
        raise Refused(f"{user.get('login')} cannot publish under {pub}.", "packages are published under the uploader's GitHub name.",
                      f"publish it as {user.get('login', '').lower()}/{name}@{ver}.")
    j = re.search(r"```json\n(\{.{1,2000}?\})\n```", body, re.S)
    if MARK not in body or not j:
        raise Refused("the issue has no upload request.", "scoop upload writes one.", "upload with: scoop upload dist/")
    try:
        req = json.loads(j.group(1))
    except ValueError:
        raise Refused("the upload request is not JSON.") from None
    want = {"scoop": int, "package": str, "version": str, "sha256": str, "size": int, "gist": str}
    if not isinstance(req, dict) or any(not isinstance(req.get(k), t) for k, t in want.items()) or req["scoop"] != 1:
        raise Refused("the upload request is incomplete.", None, "update vanilla, then scoop upload again.")
    if req["package"] != name or req["version"] != ver:
        raise Refused("the title and the upload request name different packages.")
    if not re.fullmatch(r"[0-9a-f]{64}", req["sha256"]) or not re.fullmatch(r"[0-9a-f]{20,40}", req["gist"]) or not 0 < req["size"] <= sop.MAX_SOP:
        raise Refused("the upload request has a bad checksum, gist or size.")
    if not sop.PUBLISHER.fullmatch(pub) or not sop.NAME.fullmatch(name):
        raise Refused(f"{pub}/{name} is not a valid package name.")
    try:
        sop.version_key(ver)
    except sop.SopError as e:
        raise Refused(e.message, e.why, e.fix) from None
    return pub, name, ver, req


def fetch_upload(gh, pub, name, ver, req):
    g = gh.gist(req["gist"])
    owner = ((g.get("owner") or {}).get("login") or "").lower()
    if owner != pub:
        raise Refused("the gist does not belong to the uploader.")
    files = g.get("files") or {}
    fname = f"{name}-{ver}.sop.b64"
    if list(files) != [fname]:
        raise Refused(f"the gist should hold one file, {fname}.")
    f = files[fname]
    text = gh.raw(f["raw_url"]) if f.get("truncated") or not f.get("content") else f["content"].encode()
    try:
        data = base64.b64decode(text.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise Refused("the gist's file is not base64.") from None
    if len(data) != req["size"] or sop.sha256(data) != req["sha256"]:
        raise Refused("the gist's file does not match the upload request.", "it changed between the upload and the check.", "run scoop upload again.")
    try:
        info, _ = sop.unpack(data)
    except sop.SopError as e:
        raise Refused(e.message, e.why, e.fix) from None
    if info["name"] != name or info["version"] != ver:
        raise Refused(f"the file is {info['name']}@{info['version']}, not {name}@{ver}.")
    return data, info


def record(data_dir, pub, name, ver, data, info, issue_number, now):
    """Add the file and its entry to the registry checkout. Returns the files changed."""
    meta_path = os.path.join(data_dir, "packages", pub, f"{name}.json")
    try:
        with open(meta_path) as f:
            meta = json.load(f)
    except FileNotFoundError:
        meta = {"publisher": pub, "name": name, "versions": {}}
    if ver in meta["versions"]:
        raise Refused(f"{pub}/{name}@{ver} is already published.", "a published version never changes.", "raise version in scoop.yml and build again.")
    rel = f"files/{pub}/{name}/{name}-{ver}.sop"
    entry = {k: v for k, v in info.items() if k not in ("files", "format")}
    entry.update({"sha256": sop.sha256(data), "size": len(data), "file": rel, "uploaded": now, "issue": issue_number,
                  "readme": "README.md" in info["files"]})
    meta["versions"][ver] = entry
    stable = [v for v in meta["versions"] if not sop.is_pre(v)]
    meta["latest"] = max(stable or meta["versions"], key=sop.version_key)
    os.makedirs(os.path.dirname(meta_path), exist_ok=True)
    os.makedirs(os.path.join(data_dir, os.path.dirname(rel)), exist_ok=True)
    with open(os.path.join(data_dir, rel), "wb") as f:
        f.write(data)
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=1, sort_keys=True)
    return [rel, os.path.relpath(meta_path, data_dir)]


def git(data_dir, *args):
    return subprocess.run(["git", "-C", data_dir, *args], check=True, capture_output=True, text=True).stdout


def commit(data_dir, pub, name, ver, data, info, issue_number, now):
    """Record and push, starting again from the latest registry if someone else pushed first."""
    for attempt in range(6):
        git(data_dir, "fetch", "-q", "origin", "registry")
        git(data_dir, "reset", "-q", "--hard", "origin/registry")
        changed = record(data_dir, pub, name, ver, data, info, issue_number, now)
        git(data_dir, "add", "--", *changed)
        git(data_dir, "-c", "user.name=github-actions[bot]", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-q", "-m", f"publish {pub}/{name}@{ver} (#{issue_number})")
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
    data_dir = os.environ.get("SCOOP_DATA", "data")
    try:
        r = read_request(issue)
        if r is None:
            print("not an upload")
            return 0
        pub, name, ver, req = r
        data, info = fetch_upload(gh, pub, name, ver, req)
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        commit(data_dir, pub, name, ver, data, info, issue["number"], now)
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
    blocks = ", ".join(f"`scoop.{b['name']}`" for b in info["blocks"])
    gh.answer(issue["number"], {"ok": True, "url": url, "package": f"{pub}/{name}", "version": ver},
              f"**Published {pub}/{name}@{ver}** with {blocks}. Its page is live in a minute or two: {url}\n\n```bash\nscoop pull {pub}/{name}@{ver}\n```")
    try:
        gh.dispatch_site()
    except Exception as e:                         # the next publish or push rebuilds it anyway
        print(f"could not start the site build: {e}")
    print(f"published {pub}/{name}@{ver}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
