"""Record one rating. Run by .github/workflows/rate.yml when an issue is opened.

The website's "Rate it" buttons and `blocks rate` open an issue titled `rate <publisher>/<package>` whose body is

    <!-- blocks:rate -->
    stars: 4
    review:
    Any text, at most 1000 characters (optional).

This checks that the package exists, that the rater is a user account at least a week old, and that it is not the package's publisher or
one of its uploaders. Each account has one rating per package: a new one replaces it, and `stars: 0` takes it back. The rating goes to
ratings/<publisher>/<package>.json on the registry branch; the issue is answered and closed. Review text is stored as given and escaped
wherever the website shows it.
"""

import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blk  # noqa: E402
from publish import GitHub, Refused, commit  # noqa: E402

MARK = "<!-- blocks:rate -->"
RESULT = "<!-- blocks:rated "
MAX_REVIEW = 1000
MIN_AGE_DAYS = 7


def read_rating(issue):
    """(publisher, package, rater, stars, review) from a rating issue; None if the issue is not one."""
    m = re.fullmatch(r"rate ([A-Za-z0-9-]+)/([a-z0-9-]+)", (issue.get("title") or "").strip())
    body = (issue.get("body") or "").replace("\r\n", "\n")
    if not m:
        if MARK in body:
            raise Refused("the issue's title is not `rate <publisher>/<package>`.", None, "rate it from its page on the website.")
        return None
    pub, name = m.group(1).lower(), m.group(2)
    if not blk.PUBLISHER.fullmatch(pub) or not blk.NAME.fullmatch(name):
        raise Refused(f"{pub}/{name} is not a package name.")
    user = issue.get("user") or {}
    if user.get("type") != "User":
        raise Refused("ratings come from user accounts.")
    s = re.search(r"^\s*stars:\s*([0-5])\s*$", body, re.M | re.I)
    if MARK not in body or not s:
        raise Refused("the issue has no `stars:` line.", "a rating is `stars: 1` to `stars: 5` (`stars: 0` takes yours back).")
    r = re.search(r"^\s*review:[ \t]*(.*)\Z", body, re.M | re.I | re.S)
    review = (r.group(1).strip() if r else "")
    review = re.sub(r"<!--.*?-->", "", review, flags=re.S).strip()
    if len(review) > MAX_REVIEW:
        raise Refused(f"the review is {len(review)} characters; at most {MAX_REVIEW}.")
    return pub, name, user["login"].lower(), int(s.group(1)), review


def check_rater(gh, meta, rater, now):
    pub = meta["publisher"]
    if rater == pub or any(v.get("uploader") == rater for v in meta["versions"].values()):
        raise Refused("publishers do not rate their own packages.")
    acct = gh.account(rater)
    if not acct:
        raise Refused(f"{rater} is not a GitHub account.")
    made = datetime.datetime.strptime(acct["created_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    if now - made < datetime.timedelta(days=MIN_AGE_DAYS):
        raise Refused(f"accounts can rate once they are {MIN_AGE_DAYS} days old.", "it keeps throwaway accounts from flooding the ratings.")
    if pub != rater and (gh.account(pub) or {}).get("type") == "Organization" and gh.public_member(pub, rater):
        raise Refused(f"members of {pub} do not rate its packages.")


def save(data_dir, pub, name, rater, stars, review, latest, issue_number, at):
    """Write the rating (or take it back, for 0 stars). Returns the files changed."""
    rel = f"ratings/{pub}/{name}.json"
    path = os.path.join(data_dir, rel)
    try:
        with open(path) as f:
            all_ = json.load(f)
    except FileNotFoundError:
        all_ = {}
    if stars == 0:
        if rater not in all_:
            return []
        del all_[rater]
    else:
        all_[rater] = {"stars": stars, "review": review, "at": at, "version": latest, "issue": issue_number}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(all_, f, indent=1, sort_keys=True)
    return [rel]


def answer(gh, number, result, text):
    gh.call("POST", f"/repos/{gh.repo}/issues/{number}/comments", {"body": f"{RESULT}{json.dumps(result)} -->\n{text}"})
    gh.call("PATCH", f"/repos/{gh.repo}/issues/{number}", {"state": "closed", "state_reason": "completed" if result["ok"] else "not_planned",
                                                          "labels": ["rating" if result["ok"] else "refused"]})


def main():
    with open(os.environ["GITHUB_EVENT_PATH"]) as f:
        issue = json.load(f)["issue"]
    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"])
    data_dir = os.environ.get("BLOCKS_DATA", "data")
    try:
        r = read_rating(issue)
        if r is None:
            print("not a rating")
            return 0
        pub, name, rater, stars, review = r
        try:
            with open(os.path.join(data_dir, "packages", pub, f"{name}.json")) as f:
                meta = json.load(f)
        except FileNotFoundError:
            raise Refused(f"the registry has no package {pub}/{name}.") from None
        now = datetime.datetime.now(datetime.timezone.utc)
        check_rater(gh, meta, rater, now)
        at = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        commit(data_dir, f"rate {pub}/{name} (#{issue['number']})",
               lambda d: save(d, pub, name, rater, stars, review, meta["latest"], issue["number"], at))
    except Refused as e:
        print(f"refused: {e.error}")
        answer(gh, issue["number"], {"ok": False, "error": e.error, "why": e.why, "fix": e.fix},
               f"**Not recorded.** {e.error}" + (f"\n\nWhy: {e.why}" if e.why else "") + (f"\n\nFix: {e.fix}" if e.fix else ""))
        return 0
    except Exception as e:
        print(f"failed: {type(e).__name__}: {e}")
        answer(gh, issue["number"], {"ok": False, "error": "the registry failed while recording the rating.", "fix": "try again later."},
               "**Not recorded:** the registry failed (see the workflow log). Try again.")
        return 1
    what = "Your rating is taken back." if stars == 0 else f"**Thanks!** {'★' * stars}{'☆' * (5 - stars)} for {pub}/{name} is recorded" + \
        " (it replaces your earlier one, if any). The page shows it in a minute or two."
    answer(gh, issue["number"], {"ok": True, "package": f"{pub}/{name}", "stars": stars}, what)
    try:
        gh.dispatch_site()
    except Exception as e:
        print(f"could not start the site build: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
