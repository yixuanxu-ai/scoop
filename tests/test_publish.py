"""The publish job's checks, without GitHub: python -m unittest discover tests"""

import base64
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "registry"))
import publish  # noqa: E402
import rate  # noqa: E402
import stats  # noqa: E402
import blk as sop  # noqa: E402

CODE = b'''import vanilla.blocks as blocks


class ConvBlock(blocks.nn.Block):
    def __init__(self, c):
        super().__init__()
        self.conv = blocks.nn.Conv2D(c, c, kernel_size=3)

    def forward(self, x):
        return self.conv(x)
'''
META = {"name": "blocks", "version": "0.1.0", "description": "d", "author": "a", "source": ["blocks.py"], "keywords": []}


def package(code=CODE, meta=META):
    return sop.pack(sop.metadata(meta), {"blocks.py": code}, b"# blocks\n")[0]


def issue(data, user="alice", title="publish alice/blocks@0.1.0", gist="0123456789abcdef0123", **change):
    req = {"blocks": 1, "package": "blocks", "version": "0.1.0", "sha256": sop.sha256(data), "size": len(data), "gist": gist, **change}
    return {"number": 3, "title": title, "user": {"login": user, "type": "User"},
            "body": f"{publish.MARK}\nplease\n\n```json\n{json.dumps(req)}\n```\n"}


def png(w=64, h=64):
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    raw = b"".join(b"\0" + b"\x10\x20\x30" * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


class FakeGH:
    """GitHub, as the scripts see it: a gist, accounts (team is an organization whose public member is bob) and the API calls made."""
    accounts = {"alice": {"type": "User", "created_at": "2020-01-01T00:00:00Z"}, "bob": {"type": "User", "created_at": "2020-01-01T00:00:00Z"},
                "newbie": {"type": "User", "created_at": "2026-12-30T00:00:00Z"}, "team": {"type": "Organization"}}
    members = {("team", "bob")}

    def __init__(self, data=b"", owner="alice", name="blocks-0.1.0.blk.b64", extra=None):
        files = {name: data, **(extra or {})}
        self.g = {"owner": {"login": owner}, "files": {n: {"content": base64.b64encode(b).decode(), "truncated": False} for n, b in files.items()}}
        self.calls = []

    def gist(self, gid):
        return self.g

    def account(self, login):
        return self.accounts.get(login)

    def public_member(self, org, login):
        return (org, login) in self.members


class Checks(unittest.TestCase):
    def refused(self, match, fn, *a):
        with self.assertRaises(publish.Refused) as e:
            fn(*a)
        self.assertIn(match, e.exception.error)

    def test_a_good_upload(self):
        data = package()
        pub, name, ver, req = publish.read_request(issue(data))
        got, info, media = publish.fetch_upload(FakeGH(data), pub, name, ver, req)
        self.assertEqual((got, info["blocks"][0]["name"], media), (data, "ConvBlock", {}))

    def test_other_issues_are_ignored(self):
        self.assertIsNone(publish.read_request({"title": "a bug", "body": "hello", "user": {"login": "bob", "type": "User"}}))

    def test_only_the_publisher_can_publish(self):
        self.refused("cannot publish under alice", publish.read_request, issue(package(), user="mallory"))

    def test_the_gist_must_be_the_publishers(self):
        data = package()
        self.refused("does not belong", publish.fetch_upload, FakeGH(data, owner="mallory"), "alice", "blocks", "0.1.0", publish.read_request(issue(data))[3])

    def test_the_bytes_must_match(self):
        data = package()
        req = publish.read_request(issue(data))[3]
        self.refused("does not match", publish.fetch_upload, FakeGH(data + b"x"), "alice", "blocks", "0.1.0", req)

    def test_bad_code_is_refused(self):
        bad = CODE + b"\nimport os\n"
        data = package(code=bad.replace(b"import os\n", b""))
        info_ok = publish.read_request(issue(data))[3]
        # a hand-made .blk with code that does not pass the check
        import io
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(data))
        files = {i.filename: z.read(i) for i in z.infolist()}
        files["src/blocks.py"] = bad
        j = json.loads(files["sop.json"])
        j["files"]["src/blocks.py"] = sop.sha256(bad)
        files["sop.json"] = json.dumps(j).encode()
        evil = sop._zip(files)
        req = dict(info_ok, sha256=sop.sha256(evil), size=len(evil))
        self.refused("import os", publish.fetch_upload, FakeGH(evil), "alice", "blocks", "0.1.0", req)

    def test_title_and_request_must_agree(self):
        self.refused("different packages", publish.read_request, issue(package(), title="publish alice/blocks@0.2.0"))

    def test_versions_never_change(self):
        d = tempfile.mkdtemp()
        try:
            data = package()
            info = sop.unpack(data)[0]
            publish.record(d, "alice", "blocks", "0.1.0", data, info, 3, "2026-12-27T00:00:00Z")
            meta = json.load(open(os.path.join(d, "packages", "alice", "blocks.json")))
            self.assertEqual(meta["latest"], "0.1.0")
            self.assertEqual(meta["versions"]["0.1.0"]["sha256"], sop.sha256(data))
            self.refused("already published", publish.record, d, "alice", "blocks", "0.1.0", data, info, 4, "2026-12-27T00:00:00Z")
        finally:
            shutil.rmtree(d)


    def test_organizations_publish_through_their_public_members(self):
        data = package()
        self.refused("not a public member of team", publish.read_request, issue(data, user="alice", title="publish team/blocks@0.1.0"), FakeGH(data))
        pub, name, ver, req = publish.read_request(issue(data, user="bob", title="publish team/blocks@0.1.0"), FakeGH(data))
        self.assertEqual((pub, req["uploader"]), ("team", "bob"))
        # the gist is the uploader's, not the organization's
        got = publish.fetch_upload(FakeGH(data, owner="bob"), pub, name, ver, req)
        self.assertEqual(got[0], data)
        self.refused("cannot publish under alice", publish.read_request, issue(data, user="bob"), FakeGH(data))

    def test_vanilla_0_3_uploads_are_accepted(self):
        data = package()
        old = issue(data)
        old["body"] = old["body"].replace(publish.MARK, publish.OLD_MARK).replace('"blocks": 1', '"scoop": 1')
        self.assertTrue(publish.is_old(old))
        pub, name, ver, req = publish.read_request(old)
        got, info, media = publish.fetch_upload(FakeGH(data, name="blocks-0.1.0.sop.b64"), pub, name, ver, req)
        self.assertEqual((got, media), (data, {}))
        self.assertFalse(publish.is_old(issue(data)))

    def test_pictures(self):
        data, logo, shot = package(), png(), png(400, 300)
        media = [{"file": "logo.png", "sha256": sop.sha256(logo), "size": len(logo)}, {"file": "image-1.png", "sha256": sop.sha256(shot), "size": len(shot)}]
        extra = {"blocks-0.1.0.logo.png.b64": logo, "blocks-0.1.0.image-1.png.b64": shot}
        pub, name, ver, req = publish.read_request(issue(data, media=media))
        got, info, pics = publish.fetch_upload(FakeGH(data, extra=extra), pub, name, ver, req)
        self.assertEqual({k: v[1:] for k, v in pics.items()}, {"logo.png": ("png", 64, 64), "image-1.png": ("png", 400, 300)})
        # the gist must hold exactly what the request lists, and each picture must be what it says
        self.refused("and nothing else", publish.fetch_upload, FakeGH(data, extra={**extra, "x.b64": b"x"}), pub, name, ver, req)
        self.refused("does not match", publish.fetch_upload, FakeGH(data, extra={**extra, "blocks-0.1.0.logo.png.b64": png(65)}), pub, name, ver, req)
        bad = b"GIF89a" + b"\0" * 100
        r2 = dict(req, media=[{"file": "logo.png", "sha256": sop.sha256(bad), "size": len(bad)}])
        self.refused("not a PNG", publish.fetch_upload, FakeGH(data, extra={"blocks-0.1.0.logo.png.b64": bad}), pub, name, ver, r2)
        self.refused("bad pictures", publish.read_request, issue(data, media=[{"file": "../x.png", "sha256": "0" * 64, "size": 1}]))
        d = tempfile.mkdtemp()
        try:
            publish.record(d, pub, name, ver, got, info, 3, "2026-12-31T00:00:00Z", pics, "https://github.com/x/releases/download/t/f.blk")
            v = json.load(open(os.path.join(d, "packages", "alice", "blocks.json")))["versions"]["0.1.0"]
            self.assertEqual(v["logo"], {"file": "media/alice/blocks/0.1.0/logo.png", "width": 64, "height": 64})
            self.assertEqual(len(v["images"]), 1)
            self.assertTrue(v["download"].endswith("f.blk"))
            self.assertEqual(open(os.path.join(d, v["logo"]["file"]), "rb").read(), logo)
        finally:
            shutil.rmtree(d)


def rating_issue(user="bob", title="rate alice/blocks", stars="4", review="Nice blocks.\n<!-- a comment -->"):
    return {"number": 9, "title": title, "user": {"login": user, "type": "User"},
            "body": f"{rate.MARK}\nstars: {stars}\nreview:\n{review}\n"}


class Ratings(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        data = package()
        publish.record(self.d, "alice", "blocks", "0.1.0", data, sop.unpack(data)[0], 3, "2026-12-27T00:00:00Z")
        self.meta = json.load(open(os.path.join(self.d, "packages", "alice", "blocks.json")))

    def tearDown(self):
        shutil.rmtree(self.d)

    def refused(self, match, fn, *a):
        with self.assertRaises(publish.Refused) as e:
            fn(*a)
        self.assertIn(match, e.exception.error)

    def test_a_rating(self):
        import datetime
        now = datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc)
        self.assertEqual(rate.read_rating(rating_issue()), ("alice", "blocks", "bob", 4, "Nice blocks."))
        self.assertIsNone(rate.read_rating({"title": "a bug", "body": "x", "user": {"login": "bob", "type": "User"}}))
        self.refused("no `stars:` line", rate.read_rating, rating_issue(stars="9"))
        self.refused("at most 1000", rate.read_rating, rating_issue(review="x" * 1001))
        rate.check_rater(FakeGH(), self.meta, "bob", now)
        self.refused("their own packages", rate.check_rater, FakeGH(), self.meta, "alice", now)
        self.refused("7 days old", rate.check_rater, FakeGH(), self.meta, "newbie", now)
        rate.save(self.d, "alice", "blocks", "bob", 4, "Nice.", "0.1.0", 9, "2026-12-31T00:00:00Z")
        rate.save(self.d, "alice", "blocks", "bob", 2, "", "0.1.0", 10, "2026-12-31T01:00:00Z")
        got = json.load(open(os.path.join(self.d, "ratings", "alice", "blocks.json")))
        self.assertEqual(list(got), ["bob"], "one rating per account: the new one replaces it")
        self.assertEqual(got["bob"]["stars"], 2)
        rate.save(self.d, "alice", "blocks", "bob", 0, "", "0.1.0", 11, "2026-12-31T02:00:00Z")
        self.assertEqual(json.load(open(os.path.join(self.d, "ratings", "alice", "blocks.json"))), {})

    def test_organization_members_do_not_rate_its_packages(self):
        import datetime
        now = datetime.datetime(2026, 12, 31, tzinfo=datetime.timezone.utc)
        meta = dict(self.meta, publisher="team")
        self.refused("members of team", rate.check_rater, FakeGH(), meta, "bob", now)

    def test_daily_snapshots_keep_120_days(self):
        for i in range(125):
            stats.snapshot(self.d, f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}", {"alice/blocks": i})
        s = json.load(open(os.path.join(self.d, "stats", "downloads.json")))
        self.assertEqual(len(s["days"]), 120)
        self.assertEqual(s["days"][max(s["days"])], {"alice/blocks": 124})


if __name__ == "__main__":
    unittest.main()
