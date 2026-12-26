"""Opening the auto-poster from MS POS: hidden and closed until AUTO_POSTER_URL and AUTO_POSTER_SSO_SECRET are set, admins only,
and the pass it sends is signed with the shared secret, lasts two minutes and carries only the person's and business's names.

Run from the web folder:   python -m unittest discover -s tests -v
It never touches the real database: the database settings are removed before the app is loaded.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import tempfile
import time
import unittest

for setting in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "GEMINI_API_KEY", "GOOGLE_API_KEY", "AUTO_POSTER_URL", "AUTO_POSTER_SSO_SECRET"):
    os.environ.pop(setting, None)
WEB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WEB)

import db  # noqa: E402

if not getattr(db, "LOCAL_DB", "").endswith("-test.db"):
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "auto-poster-pass-test.db")
import app as A  # noqa: E402

PASSWORD = "pass-test-1"
SECRET = "s" * 40


def b64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


class AutoPosterPass(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = A.app.test_client()
        page = cls.c.get("/login", follow_redirects=True).get_data(as_text=True)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        cls.c.post("/setup", data={"csrf": csrf, "business_name": "Pass Test Nursery", "username": "passadmin", "password": PASSWORD, "confirm": PASSWORD})

    def tearDown(self):
        os.environ.pop("AUTO_POSTER_URL", None)
        os.environ.pop("AUTO_POSTER_SSO_SECRET", None)

    def test_closed_and_hidden_until_set_up(self):
        r = self.c.get("/facebook-posts")
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("#sso=", r.headers["Location"])
        self.assertNotIn('href="/facebook-posts"', self.c.get("/").get_data(as_text=True))

    def test_signed_short_pass_to_the_auto_poster(self):
        os.environ["AUTO_POSTER_URL"] = "https://auto-poster.example.app/"
        os.environ["AUTO_POSTER_SSO_SECRET"] = SECRET
        self.assertIn('href="/facebook-posts"', self.c.get("/").get_data(as_text=True))
        r = self.c.get("/facebook-posts")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        loc = r.headers["Location"]
        self.assertTrue(loc.startswith("https://auto-poster.example.app/#sso="))
        body, sig = loc.split("#sso=")[1].split(".")
        want = base64.urlsafe_b64encode(hmac.new(SECRET.encode(), body.encode(), hashlib.sha256).digest()).decode().rstrip("=")
        self.assertEqual(sig, want)
        claims = json.loads(b64(body))
        self.assertEqual(set(claims), {"iss", "sub", "name", "biz", "iat", "exp", "n"})
        self.assertEqual((claims["iss"], claims["name"], claims["biz"]), ("placid", "passadmin", "Pass Test Nursery"))
        self.assertLessEqual(claims["exp"] - claims["iat"], 120)
        self.assertLessEqual(abs(claims["iat"] - time.time()), 5)
        self.assertNotEqual(claims["n"], json.loads(b64(self.c.get("/facebook-posts").headers["Location"].split("#sso=")[1].split(".")[0]))["n"])

    def test_short_secret_keeps_it_closed(self):
        os.environ["AUTO_POSTER_URL"] = "https://auto-poster.example.app"
        os.environ["AUTO_POSTER_SSO_SECRET"] = "short"
        self.assertNotIn("#sso=", self.c.get("/facebook-posts").headers["Location"])


if __name__ == "__main__":
    unittest.main()
