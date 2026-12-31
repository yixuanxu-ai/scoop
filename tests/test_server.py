"""The registry server, through FastAPI's test client: python -m unittest discover -s tests (needs fastapi and httpx)."""

import base64
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "registry"))
sys.path.insert(0, os.path.join(HERE, "..", "server"))

try:
    from fastapi.testclient import TestClient
except ImportError:                                       # the publish checks run without the server's packages
    TestClient = None

import blk  # noqa: E402
from test_publish import CODE, png  # noqa: E402


def package(name="blocks", version="0.1.0", code=CODE):
    meta = blk.metadata({"name": name, "version": version, "description": "d", "author": "a", "source": ["blocks.py"], "license": "MIT"})
    return blk.pack(meta, {"blocks.py": code}, b"# hello\n\nA *readme*.\n")[0]


@unittest.skipIf(TestClient is None, "fastapi is not installed")
class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        os.environ["BLOCKS_DATA"] = cls.dir
        os.environ["BLOCKS_URL"] = "http://testserver/"
        import app
        cls.app = app
        app.LIMITS["signup"] = [(3600, 1000)]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def client(self):
        return TestClient(self.app.app)

    def signup(self, name, pw="a good password"):
        c = self.client()
        r = c.post("/api/signup", json={"name": name, "password": pw})
        self.assertEqual(r.status_code, 200, r.text)
        return c

    def key(self, name, pw="a good password"):
        r = self.client().post("/api/login", json={"name": name, "password": pw, "want": "key"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": "Bearer " + r.json()["key"]}

    def upload(self, auth, data, publisher=None, media=()):
        return self.client().post("/api/upload", headers=auth, json={"publisher": publisher, "package": base64.b64encode(data).decode(),
                                                                     "media": [{"file": f, "data": base64.b64encode(b).decode()} for f, b in media]})

    def test_1_accounts(self):
        c = self.signup("ada")
        self.assertEqual(c.get("/api/me").json()["name"], "ada")
        self.assertEqual(self.client().post("/api/signup", json={"name": "ada", "password": "a good password"}).status_code, 409)
        for bad in ("-x", "Admin", "a_b", "x" * 40, "api"):
            r = self.client().post("/api/signup", json={"name": bad, "password": "a good password"})
            self.assertIn(r.status_code, (400, 409), bad)
        self.assertEqual(self.client().post("/api/signup", json={"name": "shorty", "password": "short"}).status_code, 400)
        self.assertEqual(self.client().post("/api/login", json={"name": "ada", "password": "wrong one!"}).status_code, 401)
        # the cookie counts only with X-Blocks: 1 (so other sites' forms cannot use it)
        self.assertEqual(c.post("/api/profile", json={"bio": "hi"}).status_code, 401)
        self.assertEqual(c.post("/api/profile", json={"bio": "Builds detectors.", "display": "Ada L."}, headers={"X-Blocks": "1"}).status_code, 200)
        self.assertEqual(self.app.store.account("ada")["bio"], "Builds detectors.")
        # keys
        auth = self.key("ada")
        self.assertTrue(auth["Authorization"].startswith("Bearer bk_"))
        self.assertEqual(self.client().get("/api/me", headers=auth).json()["token"], "key")
        ks = self.client().get("/api/keys", headers=auth).json()["keys"]
        self.client().delete(f"/api/keys/{ks[0]['id']}", headers=auth)
        self.assertEqual(self.client().get("/api/me", headers=auth).status_code, 401)

    def test_2_publish_pull_and_update(self):
        self.signup("bob")
        auth = self.key("bob")
        data = package()
        r = self.upload(auth, data, media=[("logo.png", png()), ("image-1.png", png(400, 300))])
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["url"], "http://testserver/p/bob/blocks/0.1.0/")
        self.assertEqual(self.upload(auth, data).status_code, 409, "a version never changes")
        self.assertEqual(self.upload(auth, package(version="0.2.0")).status_code, 200)
        c = self.client()
        meta = c.get("/api/bob/blocks.json").json()
        self.assertEqual((meta["latest"], sorted(meta["versions"])), ("0.2.0", ["0.1.0", "0.2.0"]))
        self.assertEqual(meta["versions"]["0.1.0"]["logo"]["file"], "media/bob/blocks/0.1.0/logo.png")
        f = c.get("/" + meta["versions"]["0.2.0"]["file"])
        self.assertEqual(blk.sha256(f.content), meta["versions"]["0.2.0"]["sha256"])
        self.assertEqual(c.get("/media/bob/blocks/0.1.0/logo.png").content, png())
        self.assertEqual(c.get("/api/index.json").json()[0]["downloads"], 1)
        # bad code is refused by the same check as blocks build
        evil = package(name="evil", code=CODE)
        import io
        import zipfile
        z = zipfile.ZipFile(io.BytesIO(evil))
        files = {i.filename: z.read(i) for i in z.infolist()}
        files["src/blocks.py"] = CODE + b"\nimport os\n"
        j = json.loads(files["sop.json"])
        j["files"]["src/blocks.py"] = blk.sha256(files["src/blocks.py"])
        files["sop.json"] = json.dumps(j).encode()
        r = self.upload(auth, blk._zip(files))
        self.assertEqual(r.status_code, 400)
        self.assertIn("import os", r.json()["error"])
        self.assertEqual(self.upload(auth, package(name="pics"), media=[("logo.png", b"GIF89a" + b"\0" * 64)]).status_code, 400)
        self.assertEqual(self.upload(auth, package(name="pics"), media=[("../x.png", png())]).status_code, 400)
        self.assertEqual(self.upload({}, package(name="anon")).status_code, 401)

    def test_3_organizations(self):
        owner = self.signup("carol")
        h = {"X-Blocks": "1"}
        self.assertEqual(owner.post("/api/orgs", json={"name": "lab", "display": "The Lab"}, headers=h).status_code, 200)
        self.assertEqual(owner.post("/api/orgs", json={"name": "ada"}, headers=h).status_code, 409, "users and organizations share names")
        self.signup("dan")
        dan = self.key("dan")
        self.assertEqual(self.upload(dan, package(name="lab-blocks"), publisher="lab").status_code, 403)
        self.assertEqual(owner.post("/api/orgs/lab/members", json={"name": "dan", "role": "member"}, headers=h).status_code, 200)
        r = self.upload(dan, package(name="lab-blocks"), publisher="lab")
        self.assertEqual(r.status_code, 200, r.text)
        v = self.client().get("/api/lab/lab-blocks.json").json()["versions"]["0.1.0"]
        self.assertEqual(v["uploader"], "dan")
        self.assertEqual(self.client().post("/api/orgs/lab/members", json={"name": "carol", "role": None}, headers=dan).status_code, 403,
                         "members do not change members")
        page = self.client().get("/user/lab/").text
        self.assertIn("Organization", page)
        self.assertIn("The Lab", page)
        self.assertIn("/user/dan/", page)

    def test_4_ratings(self):
        self.signup("erin")
        erin = self.key("erin")
        r = self.client().post("/api/rate", headers=erin, json={"package": "bob/blocks", "stars": 4, "review": "Nice."})
        self.assertEqual(r.status_code, 403, "a new account waits a few days")
        acct = self.app.store.account("erin")
        with self.app.store._db() as c:
            c.execute("UPDATE accounts SET created=? WHERE id=?", (time.time() - 5 * 86400, acct["id"]))
        for stars in (4, 2):
            self.assertEqual(self.client().post("/api/rate", headers=erin, json={"package": "bob/blocks", "stars": stars, "review": "<b>Nice.</b>"}).status_code, 200)
        rows = [x for x in self.app.store.ratings("bob/blocks")]
        self.assertEqual([(x["login"], x["stars"]) for x in rows], [("erin", 2)], "one rating per account")
        page = self.client().get("/p/bob/blocks/").text
        self.assertIn("&lt;b&gt;Nice.&lt;/b&gt;", page, "reviews are escaped")
        self.assertNotIn("<b>Nice.</b>", page)
        bob = self.key("bob")
        with self.app.store._db() as c:
            c.execute("UPDATE accounts SET created=? WHERE name='bob'", (time.time() - 5 * 86400,))
        self.assertEqual(self.client().post("/api/rate", headers=bob, json={"package": "bob/blocks", "stars": 5}).status_code, 403)
        self.assertEqual(self.client().post("/api/rate", headers=erin, json={"package": "bob/blocks", "stars": 0}).status_code, 200)
        self.assertEqual(self.app.store.ratings("bob/blocks"), [])

    def test_5_pages(self):
        c = self.client()
        for path in ("/", "/search.html", "/help.html", "/login.html", "/signup.html", "/account.html", "/p/bob/blocks/", "/p/bob/blocks/0.1.0/",
                     "/user/bob/", "/user/ada/", "/assets/style.css", "/assets/site.js", "/avatars/nobody"):
            r = c.get(path)
            self.assertEqual(r.status_code, 200, path)
        self.assertIn("Blocks of the day", c.get("/").text)
        self.assertIn("Builds detectors.", c.get("/user/ada/").text)
        self.assertEqual(c.get("/p/bob/nothing/").status_code, 404)
        self.assertEqual(c.get("/assets/../server/app.py").status_code, 404)
        self.assertEqual(c.get("/files/bob/blocks/..%2f..%2fregistry.db").status_code, 404)
        self.assertIn("default-src 'self'", c.get("/").headers["content-security-policy"])
        # a picture for the profile
        u = self.signup("fay")
        r = u.post("/api/avatar", content=png(96, 96), headers={"X-Blocks": "1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(c.get(r.json()["avatar"]).content, png(96, 96))
        self.assertEqual(u.post("/api/avatar", content=b"not a picture", headers={"X-Blocks": "1"}).status_code, 400)

    def test_6_claim(self):
        self.app.store.ensure_user("moved")
        tok = self.app.store.make_claim("moved")
        c = self.client()
        self.assertEqual(c.post("/api/claim", json={"token": "wrong", "password": "a good password"}).status_code, 403)
        self.assertEqual(c.post("/api/claim", json={"token": tok, "password": "a good password"}).status_code, 200)
        self.assertEqual(c.get("/api/me").json()["name"], "moved")
        self.assertEqual(self.client().post("/api/claim", json={"token": tok, "password": "another password"}).status_code, 403, "it works once")
        self.key("moved")


if __name__ == "__main__":
    unittest.main()
