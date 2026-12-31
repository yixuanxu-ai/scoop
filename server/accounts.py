"""The blocks registry's accounts, organizations, keys, ratings and download counts (SQLite, standard library only).

  accounts:  users and organizations share one namespace (a package is <account>/<package>); name is lowercase
  passwords: scrypt hashes, users only; an account without one can only be claimed with a one-time claim token
  tokens:    web sessions (30 days) and API keys (14 days), stored only as SHA-256 hashes
  members:   who may publish under an organization (owner or member)
  ratings:   one per user and package; downloads: a count per package per day (nothing about who downloaded)

No email, no recovery: a lost password means asking the registry's owner for a claim token.
"""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time

NAME = re.compile(r"[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}")          # as GitHub names, as blk.PUBLISHER
RESERVED = {"admin", "api", "blocks", "scoop", "local", "root", "registry", "help", "login", "logout", "signup", "account", "settings",
            "search", "files", "media", "avatars", "assets", "p", "user", "users", "org", "orgs", "new", "about", "vanilla", "static", "www"}
SESSION_DAYS, KEY_DAYS = 30, 14
MIN_PASSWORD = 8
RATE_AFTER_DAYS = 3
_lock = threading.Lock()
_fails = {}


class Refused(Exception):
    def __init__(self, error, status=400, why=None, fix=None):
        super().__init__(error)
        self.error, self.status, self.why, self.fix = error, status, why, fix


def _hash(tok):
    return hashlib.sha256(tok.encode()).hexdigest()


def _scrypt(pw, salt):
    return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


class Store:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with self._db() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, display TEXT NOT NULL DEFAULT '',
                bio TEXT NOT NULL DEFAULT '', link TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', avatar TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS passwords(account_id INTEGER PRIMARY KEY, salt BLOB NOT NULL, hash BLOB NOT NULL);
              CREATE TABLE IF NOT EXISTS tokens(hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL, kind TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
                created REAL NOT NULL, expires REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS members(org_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role TEXT NOT NULL, PRIMARY KEY(org_id, user_id));
              CREATE TABLE IF NOT EXISTS ratings(package TEXT NOT NULL, user_id INTEGER NOT NULL, stars INTEGER NOT NULL, review TEXT NOT NULL,
                version TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(package, user_id));
              CREATE TABLE IF NOT EXISTS downloads(package TEXT NOT NULL, day TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY(package, day));
              CREATE TABLE IF NOT EXISTS claims(hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL, expires REAL NOT NULL);
            """)

    def _db(self):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        return c

    # -- accounts --------------------------------------------------------------------------------------------------------------
    @staticmethod
    def check_name(name):
        n = (name or "").strip().lower()
        if not NAME.fullmatch(n):
            raise Refused("names are 1 to 39 lower case letters, digits and single dashes, not at the ends.", fix="for example: ada or my-lab")
        if n in RESERVED:
            raise Refused(f"{n} is reserved.")
        return n

    def _taken(self, c, n):
        if c.execute("SELECT 1 FROM accounts WHERE name=?", (n,)).fetchone():
            raise Refused(f"{n} is taken.", 409)

    def signup(self, name, password, display=""):
        n = self.check_name(name)
        if len(password or "") < MIN_PASSWORD:
            raise Refused(f"passwords are at least {MIN_PASSWORD} characters.")
        if len(password) > 256:
            raise Refused("that password is too long.")
        salt = os.urandom(16)
        with _lock, self._db() as c:
            self._taken(c, n)
            cur = c.execute("INSERT INTO accounts(name, kind, display, created) VALUES(?, 'user', ?, ?)", (n, (display or "")[:100], time.time()))
            c.execute("INSERT INTO passwords VALUES(?,?,?)", (cur.lastrowid, salt, _scrypt(password, salt)))
            return cur.lastrowid

    def _throttle(self, key, ok=None):
        """5 failures in 5 minutes lock a name or an address for a minute. ok=None checks, True clears, False records."""
        now = time.time()
        with _lock:
            f = [t for t in _fails.get(key, []) if now - t < 300]
            if ok is True:
                _fails.pop(key, None)
                return
            if ok is False:
                f.append(now)
            _fails[key] = f
            if len(f) >= 5 and now - f[-1] < 60:
                raise Refused("too many attempts. Wait a minute and try again.", 429)

    def login(self, name, password, addr):
        n = (name or "").strip().lower()
        self._throttle("u:" + n)
        self._throttle("a:" + addr)
        with self._db() as c:
            r = c.execute("SELECT a.id, p.salt, p.hash FROM accounts a JOIN passwords p ON p.account_id=a.id WHERE a.name=? AND a.kind='user'", (n,)).fetchone()
        salt = r["salt"] if r else os.urandom(16)
        good = hmac.compare_digest(_scrypt(password or "", salt), r["hash"]) if r else (_scrypt(password or "", salt) and False)
        if not good:
            self._throttle("u:" + n, False)
            self._throttle("a:" + addr, False)
            raise Refused("wrong name or password.", 401)
        self._throttle("u:" + n, True)
        return r["id"]

    def set_password(self, uid, password):
        if len(password or "") < MIN_PASSWORD:
            raise Refused(f"passwords are at least {MIN_PASSWORD} characters.")
        salt = os.urandom(16)
        with self._db() as c:
            c.execute("INSERT OR REPLACE INTO passwords VALUES(?,?,?)", (uid, salt, _scrypt(password, salt)))
            c.execute("DELETE FROM tokens WHERE account_id=? AND kind='web'", (uid,))

    def make_claim(self, name, days=7):
        """A one-time token that sets the password of an account (for accounts moved in from the GitHub registry)."""
        tok = secrets.token_urlsafe(24)
        with self._db() as c:
            r = c.execute("SELECT id FROM accounts WHERE name=? AND kind='user'", (name,)).fetchone()
            if not r:
                raise Refused(f"no user {name}.", 404)
            c.execute("INSERT INTO claims VALUES(?,?,?)", (_hash(tok), r["id"], time.time() + days * 86400))
        return tok

    def claim(self, tok, password):
        with self._db() as c:
            r = c.execute("SELECT account_id FROM claims WHERE hash=? AND expires>?", (_hash(tok or ""), time.time())).fetchone()
            if not r:
                raise Refused("that claim link is wrong or expired.", 403)
            c.execute("DELETE FROM claims WHERE account_id=?", (r["account_id"],))
        self.set_password(r["account_id"], password)
        return r["account_id"]

    def account(self, name):
        with self._db() as c:
            r = c.execute("SELECT * FROM accounts WHERE name=?", ((name or "").lower(),)).fetchone()
        return dict(r) if r else None

    def account_by_id(self, aid):
        with self._db() as c:
            r = c.execute("SELECT * FROM accounts WHERE id=?", (aid,)).fetchone()
        return dict(r) if r else None

    def ensure_user(self, name, created=None):
        """An account without a password (to be claimed); used when moving packages in."""
        n = self.check_name(name)
        with self._db() as c:
            r = c.execute("SELECT id FROM accounts WHERE name=?", (n,)).fetchone()
            if r:
                return r["id"]
            return c.execute("INSERT INTO accounts(name, kind, created) VALUES(?, 'user', ?)", (n, created or time.time())).lastrowid

    def update_profile(self, aid, **f):
        limits = {"display": 100, "bio": 300, "link": 200, "location": 80}
        vals = {}
        for k, v in f.items():
            if k not in limits or v is None:
                continue
            v = str(v).strip()
            if len(v) > limits[k]:
                raise Refused(f"the {k} is at most {limits[k]} characters.")
            if k == "link" and v and not re.fullmatch(r"https?://[^\s\"'<>]{1,200}", v):
                raise Refused("the link must start with https:// or http://.")
            vals[k] = v
        if vals:
            with self._db() as c:
                c.execute(f"UPDATE accounts SET {', '.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), aid))

    def set_avatar(self, aid, path):
        with self._db() as c:
            c.execute("UPDATE accounts SET avatar=? WHERE id=?", (path, aid))

    # -- tokens ----------------------------------------------------------------------------------------------------------------
    def issue(self, aid, kind="web", label=""):
        tok = ("bk_" if kind == "key" else "") + secrets.token_urlsafe(32)
        now = time.time()
        days = KEY_DAYS if kind == "key" else SESSION_DAYS
        with self._db() as c:
            c.execute("DELETE FROM tokens WHERE expires<?", (now,))
            c.execute("INSERT INTO tokens VALUES(?,?,?,?,?,?)", (_hash(tok), aid, kind, label[:60], now, now + days * 86400))
        return tok, now + days * 86400

    def who(self, tok):
        """The account a session or key belongs to, with the token's kind and expiry; None if it is wrong or expired."""
        if not tok:
            return None
        with self._db() as c:
            r = c.execute("SELECT a.*, t.kind AS token_kind, t.expires AS token_expires FROM tokens t JOIN accounts a ON a.id=t.account_id "
                          "WHERE t.hash=? AND t.expires>?", (_hash(tok), time.time())).fetchone()
        return dict(r) if r else None

    def revoke(self, tok):
        with self._db() as c:
            c.execute("DELETE FROM tokens WHERE hash=?", (_hash(tok or ""),))

    def keys(self, aid):
        with self._db() as c:
            return [dict(r) for r in c.execute("SELECT substr(hash, 1, 12) AS id, label, created, expires FROM tokens WHERE account_id=? AND kind='key' "
                                               "AND expires>? ORDER BY created DESC", (aid, time.time()))]

    def revoke_key(self, aid, kid):
        with self._db() as c:
            n = c.execute("DELETE FROM tokens WHERE account_id=? AND kind='key' AND substr(hash, 1, 12)=?", (aid, kid)).rowcount
        if not n:
            raise Refused("no such key.", 404)

    # -- organizations ---------------------------------------------------------------------------------------------------------
    def create_org(self, owner_id, name, display=""):
        n = self.check_name(name)
        with _lock, self._db() as c:
            self._taken(c, n)
            if c.execute("SELECT count(*) FROM members WHERE user_id=? AND role='owner'", (owner_id,)).fetchone()[0] >= 20:
                raise Refused("one person can own at most 20 organizations.")
            oid = c.execute("INSERT INTO accounts(name, kind, display, created) VALUES(?, 'org', ?, ?)", (n, (display or "")[:100], time.time())).lastrowid
            c.execute("INSERT INTO members VALUES(?,?,'owner')", (oid, owner_id))
            return oid

    def role(self, org_id, user_id):
        with self._db() as c:
            r = c.execute("SELECT role FROM members WHERE org_id=? AND user_id=?", (org_id, user_id)).fetchone()
        return r["role"] if r else None

    def members(self, org_id):
        with self._db() as c:
            return [dict(r) for r in c.execute("SELECT a.name, a.display, a.avatar, m.role FROM members m JOIN accounts a ON a.id=m.user_id "
                                               "WHERE m.org_id=? ORDER BY m.role DESC, a.name", (org_id,))]

    def orgs_of(self, user_id):
        with self._db() as c:
            return [dict(r) for r in c.execute("SELECT a.name, a.display, a.avatar, m.role FROM members m JOIN accounts a ON a.id=m.org_id "
                                               "WHERE m.user_id=? ORDER BY a.name", (user_id,))]

    def set_member(self, org_id, by_id, name, role):
        if self.role(org_id, by_id) != "owner":
            raise Refused("only an organization's owners change its members.", 403)
        u = self.account(name)
        if not u or u["kind"] != "user":
            raise Refused(f"there is no user {name}.", 404)
        with self._db() as c:
            if role is None:
                if u["id"] == by_id and c.execute("SELECT count(*) FROM members WHERE org_id=? AND role='owner'", (org_id,)).fetchone()[0] == 1:
                    raise Refused("an organization keeps at least one owner.")
                c.execute("DELETE FROM members WHERE org_id=? AND user_id=?", (org_id, u["id"]))
            else:
                if role not in ("owner", "member"):
                    raise Refused("roles are owner and member.")
                c.execute("INSERT OR REPLACE INTO members VALUES(?,?,?)", (org_id, u["id"], role))

    def may_publish(self, user, publisher):
        """Whether `user` (an account dict) may publish under `publisher` (a name). Returns the publisher's account."""
        if publisher == user["name"]:
            return user
        p = self.account(publisher)
        if not p:
            raise Refused(f"there is no account {publisher}.", 404, fix="publish under your own name, or create the organization first.")
        if p["kind"] != "org" or not self.role(p["id"], user["id"]):
            raise Refused(f"{user['name']} cannot publish under {publisher}.", 403, "packages are published under your own name, or an organization "
                          "you are a member of.", f"ask an owner of {publisher} to add you." if p["kind"] == "org" else None)
        return p

    # -- ratings and downloads -------------------------------------------------------------------------------------------------
    def rate(self, user, package, publisher, stars, review, version):
        if not isinstance(stars, int) or not 0 <= stars <= 5:
            raise Refused("ratings are 1 to 5 stars; 0 takes yours back.")
        review = (review or "").strip()
        if len(review) > 1000:
            raise Refused(f"the review is {len(review)} characters; at most 1000.")
        if publisher["id"] == user["id"] or (publisher["kind"] == "org" and self.role(publisher["id"], user["id"])):
            raise Refused("publishers do not rate their own packages.", 403)
        if time.time() - user["created"] < RATE_AFTER_DAYS * 86400:
            raise Refused(f"accounts can rate once they are {RATE_AFTER_DAYS} days old.", 403, "it keeps throwaway accounts from flooding the ratings.")
        with self._db() as c:
            if stars == 0:
                c.execute("DELETE FROM ratings WHERE package=? AND user_id=?", (package, user["id"]))
            else:
                c.execute("INSERT OR REPLACE INTO ratings VALUES(?,?,?,?,?,?)", (package, user["id"], stars, review, version, time.time()))

    def ratings(self, package=None):
        """[{package, login, stars, review, version, at}], newest first."""
        q = "SELECT r.package, a.name AS login, a.avatar, r.stars, r.review, r.version, r.at FROM ratings r JOIN accounts a ON a.id=r.user_id"
        with self._db() as c:
            rows = c.execute(q + (" WHERE r.package=?" if package else "") + " ORDER BY r.at DESC", (package,) if package else ()).fetchall()
        return [dict(r) for r in rows]

    def count_download(self, package, day):
        with self._db() as c:
            c.execute("INSERT INTO downloads VALUES(?,?,1) ON CONFLICT(package, day) DO UPDATE SET n=n+1", (package, day))

    def add_downloads(self, package, day, n):
        with self._db() as c:
            c.execute("INSERT INTO downloads VALUES(?,?,?) ON CONFLICT(package, day) DO UPDATE SET n=n+excluded.n", (package, day, n))

    def downloads(self):
        """{package: {day: n}}"""
        out = {}
        with self._db() as c:
            for r in c.execute("SELECT package, day, n FROM downloads"):
                out.setdefault(r["package"], {})[r["day"]] = r["n"]
        return out
