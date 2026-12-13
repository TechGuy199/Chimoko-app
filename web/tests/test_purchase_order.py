"""The order of Procurements: the same as the purchase file on paper, where each receipt is filed by the day it came in.

Checks that purchases are listed by purchase date (oldest first unless Newest first is chosen), that a purchase typed in late still
lands on its own day, that purchases from the same day keep the order they were entered in, and that the CSV export follows suit.

Run from the web folder:   python -m unittest discover -s tests -v
It never touches the real database: the database settings are removed before the app is loaded.
"""
import os
import re
import sys
import tempfile
import unittest

for setting in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "ALLOW_SIGNUP", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
    os.environ.pop(setting, None)
# The site normally allows one company; these tests register several
os.environ["ALLOW_SIGNUP"] = "1"
WEB = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, WEB)

import db  # noqa: E402

if "app" not in sys.modules:   # run with the other tests, the app is already loaded on their throwaway database
    db.LOCAL_DB = os.path.join(tempfile.mkdtemp(), "order-test.db")
import app as A  # noqa: E402

PASSWORD = "order-test-1"


def csrf_of(client, path="/appearance"):
    return re.search(r'name="csrf" value="([^"]+)"', client.get(path).get_data(as_text=True)).group(1)


class PurchaseOrder(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = A.app.test_client()
        cls.client.post("/setup", data={
            "csrf": csrf_of(cls.client, "/setup"), "mode": "real", "business_name": "Order Test Farm", "username": "orderowner",
            "password": PASSWORD, "confirm": PASSWORD,
        })
        # Entered in this order: the March receipt is typed in last, as an old hard copy found later would be
        for code, day in (("ORD-FEB-A", "2026-02-10"), ("ORD-JAN", "2026-01-05"), ("ORD-FEB-B", "2026-02-10"), ("ORD-MAR", "2026-03-01")):
            cls.client.post("/inventory/purchase", data={
                "csrf": csrf_of(cls.client), "origin": "inventory", "in_inventory": ["0", "1"], "category": "General", "department": "General",
                "item_code": code, "name": f"Item {code}", "quantity": "5", "unit_cost": "10", "payment_status": "Paid", "purchase_date": day,
            })

    @staticmethod
    def codes(text):
        """The item codes in the order they first appear (each row shows its code more than once)."""
        seen = []
        for code in re.findall(r"ORD-[A-Z]+(?:-[AB])?", text):
            if code not in seen:
                seen.append(code)
        return seen

    def listed(self, query=""):
        return self.codes(self.client.get("/procurements" + query).get_data(as_text=True))

    def test_oldest_first_by_purchase_date(self):
        self.assertEqual(self.listed(), ["ORD-JAN", "ORD-FEB-A", "ORD-FEB-B", "ORD-MAR"])

    def test_newest_first(self):
        self.assertEqual(self.listed("?order=newest"), ["ORD-MAR", "ORD-FEB-B", "ORD-FEB-A", "ORD-JAN"])

    def test_unknown_order_falls_back_to_oldest_first(self):
        self.assertEqual(self.listed("?order=sideways"), ["ORD-JAN", "ORD-FEB-A", "ORD-FEB-B", "ORD-MAR"])

    def test_csv_follows_the_same_order(self):
        rows = self.client.get("/procurements.csv?order=newest").get_data(as_text=True)
        self.assertEqual(self.codes(rows), ["ORD-MAR", "ORD-FEB-B", "ORD-FEB-A", "ORD-JAN"])


if __name__ == "__main__":
    unittest.main()
