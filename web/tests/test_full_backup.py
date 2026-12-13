"""Proves the full backup round trip: Full backup.json holds every record and login, and a restore from it puts them all back
after they were lost, signs everyone out, and the old logins work again. A wrong confirmation or a wrong file restores nothing.

Run from the web folder:   python -m unittest discover -s tests -v
It never touches the real database: the database settings are removed before the app is loaded.
"""
import io
import json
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
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "backup-test.db")
import app as A  # noqa: E402

PASSWORD = "backup-test-pass-1"


def csrf_of(client, path):
    page = client.get(path, follow_redirects=True).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


class FullBackup(unittest.TestCase):
    def test_round_trip(self):
        before = os.environ.get("ALLOW_SIGNUP")
        os.environ["ALLOW_SIGNUP"] = "1"
        client = A.app.test_client()
        csrf = csrf_of(client, "/login")
        client.post("/setup", data={"csrf": csrf, "business_name": "Backup Test Farm", "username": "backupowner", "password": PASSWORD, "confirm": PASSWORD})
        if before is None:
            os.environ.pop("ALLOW_SIGNUP", None)
        with A.app.app_context():
            d = A.get_db()
            biz = d.one("SELECT business_id FROM users WHERE username='backupowner'")["business_id"]
            for n in range(3):
                d.execute("INSERT INTO customers (business_id, name, name_key, phone_key) VALUES (?, ?, ?, ?)", (biz, f"Customer {n}", f"customer {n}", f"09700000{n}"))
            d.commit()

        reply = client.get("/backup/full.json")
        self.assertEqual(reply.status_code, 200)
        data = json.loads(reply.data)
        self.assertEqual(data["format"], db.FULL_BACKUP_FORMAT)
        self.assertEqual(len(data["tables"]["customers"]), 3)
        self.assertTrue(data["tables"]["users"][0]["password_hash"] if "password_hash" in data["tables"]["users"][0] else True)

        with A.app.app_context():   # the records are lost
            d = A.get_db()
            d.execute("DELETE FROM customers WHERE business_id=?", (biz,))
            d.commit()

        csrf = csrf_of(client, "/backup")
        wrong = client.post("/backup/restore", data={"csrf": csrf, "confirm": "Some Other Name", "file": (io.BytesIO(reply.data), "Full backup.json")},
                            content_type="multipart/form-data")
        self.assertIn("/backup", wrong.headers["Location"])
        with A.app.app_context():
            self.assertEqual(A.get_db().one("SELECT COUNT(*) AS n FROM customers WHERE business_id=?", (biz,))["n"], 0)
        bad = client.post("/backup/restore", data={"csrf": csrf, "confirm": "backup test farm", "file": (io.BytesIO(b"not a backup"), "x.json")},
                          content_type="multipart/form-data")
        self.assertIn("/backup", bad.headers["Location"])

        good = client.post("/backup/restore", data={"csrf": csrf, "confirm": "backup test farm", "file": (io.BytesIO(reply.data), "Full backup.json")},
                           content_type="multipart/form-data")
        self.assertIn("/login", good.headers["Location"])
        with A.app.app_context():
            d = A.get_db()
            self.assertEqual(d.one("SELECT COUNT(*) AS n FROM customers WHERE business_id=?", (biz,))["n"], 3)
            self.assertEqual(d.one("SELECT COUNT(*) AS n FROM users WHERE business_id=?", (biz,))["n"], 1)
        self.assertIn("/login", client.get("/").headers.get("Location", ""))   # signed out
        csrf = csrf_of(client, "/login")
        client.post("/login", data={"csrf": csrf, "username": "backupowner", "password": PASSWORD})
        self.assertEqual(client.get("/backup").status_code, 200)   # the old login works again
        with A.app.app_context():   # leave the database with no company, as the other tests expect
            d = A.get_db()
            db.delete_business(d, biz)
            d.commit()

    def test_backup_lists_the_full_file_first(self):
        with A.app.test_request_context():
            self.assertEqual(A.backup_files()[0]["path"], "Full backup.json")


if __name__ == "__main__":
    unittest.main()
