"""Proves the two Google Drive backup targets, Drive A and Drive B: a connection made before Drive B existed carries on as Drive A, Drive B
connects through the same callback address, the two must be different Google accounts, Back up now and the nightly backup save to each
drive connected, one drive failing never stops the other, and neither connection is ever put in a backup file.

Run from the web folder:   python -m unittest discover -s tests -v
It never touches the real database or Google: the database settings are removed before the app is loaded, and Google Drive is a fake.
"""
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlparse

for setting in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_REDIRECT_URI"):
    os.environ.pop(setting, None)
WEB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WEB)

import db  # noqa: E402

if not getattr(db, "LOCAL_DB", "").endswith("-test.db"):
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "drive-test.db")
import app as A  # noqa: E402
import gdrive  # noqa: E402

PASSWORD = "drive-test-pass-1"
EMAILS = {"code-a": "farm.a@example.com", "code-b": "farm.b@example.com", "code-same": "farm.a@example.com"}


class FakeDrive:
    """Google Drive for the tests: one store of files per Google account, found by the access token."""

    def __init__(self):
        self.files = {}      # access token -> {file id: (name, parent)}
        self.broken = set()  # access tokens whose uploads fail
        self.revoked = []
        self.count = 0

    def _new(self, access, name, parent):
        self.count += 1
        file_id = f"f{self.count}"
        self.files.setdefault(access, {})[file_id] = (name, parent)
        return file_id

    def exchange(self, code, redirect_uri):
        return {"access_token": "at-" + code, "refresh_token": "rt-" + code, "expires_in": 3600}, EMAILS[code]

    def refresh(self, refresh_token):
        return "at-" + refresh_token[3:], 3600

    def usable(self, access, file_id):
        return file_id in self.files.get(access, {})

    def make_folder(self, access, name, parent=None):
        return self._new(access, name, parent)

    def put_file(self, access, name, data, mimetype, parent, file_id=None):
        if access in self.broken:
            raise gdrive.DriveError("Google said: the Drive is full")
        if file_id and file_id in self.files.get(access, {}):
            return file_id
        return self._new(access, name, parent)

    def delete_file(self, access, file_id):
        self.files.get(access, {}).pop(file_id, None)

    def revoke(self, token):
        self.revoked.append(token)

    def names(self, access):
        return {name for name, _ in self.files.get(access, {}).values()}


def csrf_of(client, path):
    page = client.get(path, follow_redirects=True).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


class DriveBackups(unittest.TestCase):
    def setUp(self):
        self.env = {k: os.environ.get(k) for k in ("ALLOW_SIGNUP", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "CRON_SECRET")}
        os.environ.update(ALLOW_SIGNUP="1", GOOGLE_CLIENT_ID="test-client", GOOGLE_CLIENT_SECRET="test-secret", CRON_SECRET="test-cron")
        self.drive = FakeDrive()
        self.patches = [mock.patch.object(gdrive, name, getattr(self.drive, name))
                        for name in ("exchange", "refresh", "usable", "make_folder", "put_file", "delete_file", "revoke")]
        for p in self.patches:
            p.start()
        self.client = A.app.test_client()
        csrf = csrf_of(self.client, "/login")
        self.client.post("/setup", data={"csrf": csrf, "business_name": "Drive Test Farm", "username": "driveowner", "password": PASSWORD,
                                         "confirm": PASSWORD})
        with A.app.app_context():
            d = A.get_db()
            self.biz = d.one("SELECT business_id FROM users WHERE username='driveowner'")["business_id"]
            d.execute("INSERT INTO customers (business_id, name, name_key, phone_key) VALUES (?, ?, ?, ?)", (self.biz, "Kept Customer", "kept customer", "0970000099"))
            d.commit()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        with A.app.app_context():   # leave the database with no company, as the other tests expect
            d = A.get_db()
            db.delete_business(d, self.biz)
            d.commit()
        for key, value in self.env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def connect(self, slot, code):
        """Goes through Connect Drive A or B and Google's sign-in, as an admin would."""
        start = self.client.post("/backup/drive/connect", data={"csrf": csrf_of(self.client, "/backup"), "slot": slot})
        state = parse_qs(urlparse(start.headers["Location"]).query)["state"][0]
        self.assertTrue(state.startswith(slot + "."))
        return self.client.get(f"/backup/drive/callback?state={state}&code={code}", follow_redirects=True).get_data(as_text=True)

    def row(self, table):
        with A.app.app_context():
            return A.get_db().one(f"SELECT * FROM {table} WHERE business_id=?", (self.biz,))

    def old_style_link(self):
        """A connection saved the way the app did before Drive B: one row in drive_links."""
        with A.app.app_context():
            d, key = A.get_db(), A.app.config["SECRET_KEY"]
            d.execute("""INSERT INTO drive_links (business_id, email, refresh_token, access_token, access_until, folder_id, connected_by, connected_at)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                      (self.biz, EMAILS["code-a"], gdrive.seal(key, "rt-code-a"), gdrive.seal(key, "at-code-a"), gdrive.now_seconds() + 3600,
                       self.drive.make_folder("at-code-a", "Drive Test Farm backups"), "driveowner", "2026-12-20 10:00:00"))
            d.commit()

    def backup_now(self, slot):
        csrf = csrf_of(self.client, "/backup")
        files = self.client.get("/backup/files.json").get_json()
        answers = [self.client.post("/backup/drive/file", data={"csrf": csrf, "slot": slot, "path": f["path"], "first": "1" if i == 0 else ""}).get_json()
                   for i, f in enumerate(files)]
        answers.append(self.client.post("/backup/drive/file", data={"csrf": csrf, "slot": slot, "done": "1", "files": str(len(files))}).get_json())
        return answers

    def cron(self):
        return self.client.get("/cron/drive-backups", headers={"Authorization": "Bearer test-cron"}).get_json()

    def test_earlier_connection_is_drive_a_and_drive_b_connects_beside_it(self):
        self.old_style_link()
        page = self.client.get("/backup").get_data(as_text=True)
        self.assertIn("Connected to <strong>farm.a@example.com</strong>", page)
        self.assertIn("Connect Drive B", page)
        self.assertNotIn("Connect Drive A", page)
        # The connect button loads the page in full, so the browser can go on to Google's sign-in (nav.js would read that as no connection)
        self.assertRegex(page, r'action="/backup/drive/connect" data-full-reload')

        page = self.connect("B", "code-b")
        self.assertIn("Drive B is connected (farm.b@example.com)", page)
        self.assertEqual(self.row("drive_links")["email"], "farm.a@example.com")   # Drive A untouched
        self.assertEqual(self.row("drive_links_b")["email"], "farm.b@example.com")
        self.assertIn("Disconnect Drive A", page)
        self.assertIn("Disconnect Drive B", page)
        self.assertIn('data-drive-slots="A,B"', page)

    def test_drive_b_must_be_another_google_account(self):
        self.connect("A", "code-a")
        page = self.connect("B", "code-same")
        self.assertIn("is already Drive A", page)
        self.assertIsNone(self.row("drive_links_b"))
        self.assertEqual(self.drive.revoked, [])   # Drive A's access is not withdrawn

    def test_a_sign_in_for_one_drive_cannot_land_on_the_other(self):
        self.client.post("/backup/drive/connect", data={"csrf": csrf_of(self.client, "/backup"), "slot": "B"})
        with self.client.session_transaction() as s:
            token = s["drive_state"]
        page = self.client.get(f"/backup/drive/callback?state=A.{token}&code=code-a", follow_redirects=True).get_data(as_text=True)
        self.assertIn("did not start from this page", page)
        self.assertIsNone(self.row("drive_links"))
        self.assertIsNone(self.row("drive_links_b"))

    def test_back_up_now_saves_to_the_drive_named(self):
        self.connect("A", "code-a")
        self.connect("B", "code-b")
        self.assertTrue(all(a["ok"] for a in self.backup_now("B")))
        self.assertIn("Full backup.json", self.drive.names("at-code-b"))
        self.assertNotIn("Full backup.json", self.drive.names("at-code-a"))
        self.assertTrue(self.row("drive_links_b")["last_at"])
        self.assertFalse(self.row("drive_links")["last_at"])
        self.assertTrue(all(a["ok"] for a in self.backup_now("A")))
        self.assertIn("Full backup.json", self.drive.names("at-code-a"))
        # Each drive keeps its own record of the files it holds
        with A.app.app_context():
            d = A.get_db()
            for table in ("drive_files", "drive_files_b"):
                self.assertTrue(d.one(f"SELECT 1 AS x FROM {table} WHERE business_id=? AND path='Full backup.json'", (self.biz,)))

    def test_one_drive_failing_does_not_stop_the_other(self):
        self.connect("A", "code-a")
        self.connect("B", "code-b")
        self.drive.broken.add("at-code-a")
        answer = self.backup_now("A")[0]
        self.assertFalse(answer["ok"])
        self.assertIn("Drive A", answer["error"])
        self.assertTrue(all(a["ok"] for a in self.backup_now("B")))

        self.assertEqual(self.cron(), {"backed_up": 1, "failed": 1})
        self.assertIn("Full backup.json", self.drive.names("at-code-b"))
        self.assertIn("Drive is full", self.row("drive_links")["last_error"])
        self.assertEqual(self.row("drive_links_b")["last_error"], "")
        self.assertEqual(self.row("drive_links_b")["last_by"], A.DRIVE_NIGHTLY_BY)
        with A.app.app_context():
            alerts = [r["title"] for r in A.get_db().all("SELECT title FROM notifications WHERE business_id=?", (self.biz,))]
        self.assertIn("The nightly backup to Google Drive A failed", alerts)
        self.assertEqual(self.cron(), {"backed_up": 0, "failed": 0})   # once a night only

    def test_nightly_backup_goes_to_both_drives(self):
        self.connect("A", "code-a")
        self.connect("B", "code-b")
        self.assertEqual(self.cron(), {"backed_up": 2, "failed": 0})
        for access in ("at-code-a", "at-code-b"):
            self.assertIn("Full backup.json", self.drive.names(access))
            self.assertIn("Master Backup.xlsx", self.drive.names(access))

    def test_nightly_backup_can_be_off_for_one_drive(self):
        self.connect("A", "code-a")
        self.connect("B", "code-b")
        self.client.post("/backup/drive/settings", data={"csrf": csrf_of(self.client, "/backup"), "slot": "A"})   # box unticked
        self.assertEqual(self.row("drive_links")["auto"], 0)
        self.assertEqual(self.row("drive_links_b")["auto"], 1)
        self.assertEqual(self.cron(), {"backed_up": 1, "failed": 0})
        self.assertNotIn("Full backup.json", self.drive.names("at-code-a"))

    def test_disconnecting_drive_b_leaves_drive_a(self):
        self.connect("A", "code-a")
        self.connect("B", "code-b")
        self.client.post("/backup/drive/disconnect", data={"csrf": csrf_of(self.client, "/backup"), "slot": "B"})
        self.assertIsNone(self.row("drive_links_b"))
        self.assertTrue(self.row("drive_links")["refresh_token"])
        self.assertEqual(self.drive.revoked, ["rt-code-b"])

    def test_connections_are_never_in_a_backup_and_records_are_untouched(self):
        self.connect("A", "code-a")
        self.connect("B", "code-b")
        self.cron()
        data = json.loads(self.client.get("/backup/full.json").data)
        for table in ("drive_links", "drive_files", "drive_links_b", "drive_files_b"):
            self.assertNotIn(table, data["tables"])
        self.assertNotIn("rt-code", json.dumps(data))
        with A.app.app_context():
            self.assertEqual(A.get_db().one("SELECT COUNT(*) AS n FROM customers WHERE business_id=?", (self.biz,))["n"], 1)


if __name__ == "__main__":
    unittest.main()
