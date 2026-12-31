"""Daily download counts. Run by .github/workflows/stats.yml once a day.

Every published file is also an asset of its package's GitHub release (tag blocks/<publisher>/<package>), and `blocks pull` downloads
that copy first, so GitHub's download counts are the package's downloads. This reads them and stores one snapshot a day in
stats/downloads.json on the registry branch: {"days": {"2026-12-31": {"publisher/package": total so far}}}, the last 120 days. The
website's lists come from the differences between days (trending: the last 7 days; rising: this week against the week before).
Nothing about who downloads is known or kept.
"""

import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from publish import GitHub, commit  # noqa: E402

KEEP_DAYS = 120


def totals(gh):
    """{'publisher/package': downloads of all its files} from the registry's releases."""
    out, page = {}, 1
    while True:
        rels = gh.call("GET", f"/repos/{gh.repo}/releases?per_page=100&page={page}")
        for r in rels:
            tag = r.get("tag_name") or ""
            parts = tag.split("/")
            if len(parts) == 3 and parts[0] == "blocks":
                out[f"{parts[1]}/{parts[2]}"] = sum(a.get("download_count", 0) for a in r.get("assets") or [])
        if len(rels) < 100:
            return out
        page += 1


def snapshot(data_dir, day, counts):
    rel = "stats/downloads.json"
    path = os.path.join(data_dir, rel)
    try:
        with open(path) as f:
            s = json.load(f)
    except FileNotFoundError:
        s = {"days": {}}
    s["days"][day] = counts
    for d in sorted(s["days"])[:-KEEP_DAYS]:
        del s["days"][d]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(s, f, indent=1, sort_keys=True)
    return [rel]


def main():
    gh = GitHub(os.environ["GITHUB_TOKEN"], os.environ["GITHUB_REPOSITORY"])
    data_dir = os.environ.get("BLOCKS_DATA", "data")
    day = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    counts = totals(gh)
    commit(data_dir, f"downloads on {day}", lambda d: snapshot(d, day, counts))
    gh.dispatch_site()
    print(f"{len(counts)} packages, {sum(counts.values())} downloads in all")
    return 0


if __name__ == "__main__":
    sys.exit(main())
