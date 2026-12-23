"""The read-only stock feed for the auto-poster: closed without STOCK_FEED_KEY, refuses a wrong key, and with the right key
gives what is on the POS and what is still growing, with no costs, customers or other figures from the books.

Run from the web folder:   python -m unittest discover -s tests -v
It never touches the real database: the database settings are removed before the app is loaded.
"""
import os
import re
import sys
import tempfile
import unittest

for setting in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "GEMINI_API_KEY", "GOOGLE_API_KEY", "STOCK_FEED_KEY"):
    os.environ.pop(setting, None)
WEB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WEB)

import db  # noqa: E402

if not getattr(db, "LOCAL_DB", "").endswith("-test.db"):
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "stock-feed-test.db")
import app as A  # noqa: E402

PASSWORD = "stock-feed-1"


class StockFeed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = A.app.test_client()
        page = c.get("/login", follow_redirects=True).get_data(as_text=True)
        csrf = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        c.post("/setup", data={"csrf": csrf, "business_name": "Feed Test Nursery", "username": "feedadmin", "password": PASSWORD, "confirm": PASSWORD})
        with A.app.app_context():
            d = A.get_db()
            biz = d.one("SELECT id FROM businesses ORDER BY id LIMIT 1")["id"]
            d.execute("INSERT INTO pos_products (business_id, item_code, name, category, quantity, price) VALUES (?, 'TOM-SDL', 'Tomato seedlings', 'Seedlings', 4000, 1.5)", (biz,))
            d.execute("INSERT INTO pos_products (business_id, item_code, name, category, quantity, price) VALUES (?, 'CAB-SDL', 'Cabbage seedlings', 'Seedlings', 0, 1.0)", (biz,))
            d.commit()

    def tearDown(self):
        os.environ.pop("STOCK_FEED_KEY", None)

    def test_closed_without_a_key_on_the_server(self):
        self.assertEqual(A.app.test_client().get("/feed/stock").status_code, 503)

    def test_wrong_key_refused(self):
        os.environ["STOCK_FEED_KEY"] = "right-key-123"
        r = A.app.test_client().get("/feed/stock", headers={"Authorization": "Bearer wrong"})
        self.assertEqual(r.status_code, 401)

    def test_right_key_gives_stock_only(self):
        os.environ["STOCK_FEED_KEY"] = "right-key-123"
        r = A.app.test_client().get("/feed/stock", headers={"Authorization": "Bearer right-key-123"})
        self.assertEqual(r.status_code, 200)
        j = r.get_json()
        self.assertEqual(j["business"]["name"], "Feed Test Nursery")
        self.assertEqual([i["name"] for i in j["items"]], ["Tomato seedlings"])
        self.assertEqual(j["items"][0]["quantity"], 4000)
        self.assertNotIn("unit_cost", r.get_data(as_text=True))
        self.assertIn("growing", j)


if __name__ == "__main__":
    unittest.main()
