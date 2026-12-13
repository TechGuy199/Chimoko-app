"""Proves WIPE_ALL_DATA empties the site once: every company, login and record goes, sign-up opens for a first company, an old
sign-in does not carry into the new account, and the same word does not wipe again.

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
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "wipe-test.db")
import app as A  # noqa: E402

PASSWORD = "wipe-test-pass-1"


def register(client, name, username):
    page = client.get("/login", follow_redirects=True).get_data(as_text=True)
    csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    return client.post("/setup", data={"csrf": csrf, "business_name": name, "username": username, "password": PASSWORD, "confirm": PASSWORD})


def count(table):
    with A.app.app_context():
        return A.get_db().one(f"SELECT COUNT(*) AS n FROM {table}")["n"]


class WipeAllData(unittest.TestCase):
    def test_wipe_once(self):
        os.environ["ALLOW_SIGNUP"] = "1"
        old = A.app.test_client()
        register(old, "Old Demo Co", "olddemo")
        self.assertGreaterEqual(count("businesses"), 1)
        os.environ.pop("ALLOW_SIGNUP", None)

        self.assertTrue(db.wipe_all_data("fresh-start-1"))
        self.assertEqual(count("businesses"), 0)
        self.assertEqual(count("users"), 0)
        self.assertFalse(db.wipe_all_data("fresh-start-1"))   # the same word never wipes twice

        with A.app.app_context():
            self.assertTrue(A.signup_open(A.get_db()))
        new = A.app.test_client()
        register(new, "Placid Seedlings", "placidowner")
        self.assertEqual(count("businesses"), 1)
        # the browser signed in before the wipe is now signed out, not inside the new company
        self.assertIn("/login", old.get("/").headers.get("Location", ""))
        self.assertFalse(db.wipe_all_data("fresh-start-1"))
        self.assertEqual(count("businesses"), 1)


if __name__ == "__main__":
    unittest.main()
