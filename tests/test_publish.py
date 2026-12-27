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
import sop  # noqa: E402

CODE = b'''import vanilla.scoop as scoop


class ConvBlock(scoop.nn.Block):
    def __init__(self, c):
        super().__init__()
        self.conv = scoop.nn.Conv2D(c, c, kernel_size=3)

    def forward(self, x):
        return self.conv(x)
'''
META = {"name": "blocks", "version": "0.1.0", "description": "d", "author": "a", "source": ["blocks.py"], "keywords": []}


def package(code=CODE, meta=META):
    return sop.pack(sop.metadata(meta), {"blocks.py": code}, b"# blocks\n")[0]


def issue(data, user="alice", title="publish alice/blocks@0.1.0", gist="0123456789abcdef0123", **change):
    req = {"scoop": 1, "package": "blocks", "version": "0.1.0", "sha256": sop.sha256(data), "size": len(data), "gist": gist, **change}
    return {"number": 3, "title": title, "user": {"login": user, "type": "User"},
            "body": f"{publish.MARK}\nplease\n\n```json\n{json.dumps(req)}\n```\n"}


class FakeGH:
    def __init__(self, data, owner="alice", name="blocks-0.1.0.sop.b64"):
        self.g = {"owner": {"login": owner}, "files": {name: {"content": base64.b64encode(data).decode(), "truncated": False}}}

    def gist(self, gid):
        return self.g


class Checks(unittest.TestCase):
    def refused(self, match, fn, *a):
        with self.assertRaises(publish.Refused) as e:
            fn(*a)
        self.assertIn(match, e.exception.error)

    def test_a_good_upload(self):
        data = package()
        pub, name, ver, req = publish.read_request(issue(data))
        got, info = publish.fetch_upload(FakeGH(data), pub, name, ver, req)
        self.assertEqual((got, info["blocks"][0]["name"]), (data, "ConvBlock"))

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
        # a hand-made .sop with code that does not pass the check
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


if __name__ == "__main__":
    unittest.main()
