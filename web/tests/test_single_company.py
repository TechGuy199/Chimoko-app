"""Proves the site belongs to one company: once a business has registered, nobody can register another one or start a
demo, and the sign-in page carries that company's name instead of offering sign-up.

Run from the web folder:   python -m unittest discover -s tests -v
It never touches the real database: the database settings are removed before the app is loaded.
"""
import os
import re
import sys
import tempfile
import unittest

for setting in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
    os.environ.pop(setting, None)
WEB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WEB)

import db  # noqa: E402

if not getattr(db, "LOCAL_DB", "").endswith("-test.db"):
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "single-company-test.db")
import app as A  # noqa: E402

PASSWORD = "single-company-1"


def csrf_of(client, path):
    found = re.search(r'name="csrf" value="([^"]+)"', client.get(path, follow_redirects=True).get_data(as_text=True))
    return found.group(1)


def register(client, name, username):
    return client.post("/setup", data={
        "csrf": csrf_of(client, "/login"), "business_name": name, "username": username, "password": PASSWORD, "confirm": PASSWORD,
    })


class SingleCompany(unittest.TestCase):
    def setUp(self):
        self.saved = os.environ.pop("ALLOW_SIGNUP", None)

    def tearDown(self):
        if self.saved is not None:
            os.environ["ALLOW_SIGNUP"] = self.saved

    def businesses(self):
        with A.app.app_context():
            return A.get_db().one("SELECT COUNT(*) AS n FROM businesses")["n"]

    def test_only_one_company_can_register(self):
        client = A.app.test_client()
        with A.app.app_context():
            open_now = A.signup_open(A.get_db())
        if open_now:
            register(client, "Placid Seedlings", "placidowner")
        before = self.businesses()
        self.assertGreaterEqual(before, 1)

        other = A.app.test_client()
        response = register(other, "Someone Else Ltd", "someoneelse")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.businesses(), before)
        self.assertEqual(other.get("/setup").status_code, 302)
        # The old demo address leads to the sign-in page too, and starts nothing
        self.assertEqual(other.get("/setup?demo=1").status_code, 302)
        other.post("/setup", data={"csrf": csrf_of(other, "/login"), "mode": "demo", "business_name": "Demo", "username": "demo1",
                                   "password": PASSWORD, "confirm": PASSWORD})
        self.assertEqual(self.businesses(), before)

        page = other.get("/login").get_data(as_text=True)
        self.assertNotIn("Register a new business", page)
        self.assertNotIn("demo", page.lower())
        with A.app.app_context():
            company = A.site_company(A.get_db())
        self.assertIn(f"Sign in to {company['name']}", page)


if __name__ == "__main__":
    unittest.main()
