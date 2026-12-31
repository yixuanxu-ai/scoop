"""Move the old GitHub registry's data into the server: python server/migrate.py <registry branch checkout>

Copies packages/, files/ and media/ (checking every file against its hash), makes an account (without a password) for each publisher,
moves ratings and download totals if there are any, and prints a one-time link per moved account that sets its password.
Run it once, before the server takes uploads; it refuses to overwrite a package that is already there.
"""

import datetime
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "registry"))
sys.path.insert(0, HERE)
import blk  # noqa: E402
from accounts import Store  # noqa: E402

DATA = os.path.expanduser(os.environ.get("BLOCKS_DATA", "~/blocks-server/data"))
SITE = os.environ.get("BLOCKS_URL", "https://blocks.yixuan.bot.nu/")


def main(src):
    store = Store(os.path.join(DATA, "registry.db"))
    moved = set()
    pk = os.path.join(src, "packages")
    for pub in sorted(os.listdir(pk)):
        if not os.path.isdir(os.path.join(pk, pub)):
            continue
        for f in sorted(os.listdir(os.path.join(pk, pub))):
            if not f.endswith(".json"):
                continue
            with open(os.path.join(pk, pub, f)) as fh:
                m = json.load(fh)
            dst = os.path.join(DATA, "packages", pub, f)
            if os.path.exists(dst):
                sys.exit(f"{dst} exists: not overwriting it")
            first = min(v["uploaded"] for v in m["versions"].values())
            for ver, v in m["versions"].items():
                with open(os.path.join(src, v["file"]), "rb") as fh:
                    b = fh.read()
                assert blk.sha256(b) == v["sha256"], f"{pub}/{m['name']}@{ver} does not match its hash"
                blk.unpack(b)
                for rel in [v["file"]] + [p["file"] for p in ([v["logo"]] if v.get("logo") else []) + v.get("images", [])]:
                    os.makedirs(os.path.dirname(os.path.join(DATA, rel)), exist_ok=True)
                    shutil.copyfile(os.path.join(src, rel), os.path.join(DATA, rel))
                v.pop("download", None)
                v.pop("issue", None)
            m.setdefault("first", first)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w") as fh:
                json.dump(m, fh, indent=1, sort_keys=True)
            made = datetime.datetime.strptime(first, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
            store.ensure_user(pub, made)
            moved.add(pub)
            print(f"moved {pub}/{m['name']} ({', '.join(sorted(m['versions']))})")
    stats = os.path.join(src, "stats", "downloads.json")
    if os.path.exists(stats):
        with open(stats) as fh:
            days = json.load(fh)["days"]
        last = days[max(days)] if days else {}
        for k, n in last.items():
            if n:
                store.add_downloads(k, max(days), n)
    for pub in sorted(moved):
        tok = store.make_claim(pub, days=30)
        print(f"set the password of {pub} (once, within 30 days): {SITE}claim.html#token={tok}")


if __name__ == "__main__":
    main(sys.argv[1])
