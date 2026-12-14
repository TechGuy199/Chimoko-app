"""A one-off load of Placid Seedlings' 2026 books (daily cash sales, customer accounts, daily cash payments) into the app.

The books were cleaned off the app into one file (Placid books 2026.json.gz). An admin uploads it once on the Backups page
(/backup/import-books); it goes in, in one transaction, and app_meta remembers it was done, so a second upload does nothing.
No copy of the books is kept in the code.

Money is entered as 'Not recorded' (how it was paid is not in the books), so the cash, bank and mobile money balances in
Accounts are not moved by a year of history.
"""
import gzip
import json

from db import IS_POSTGRES

MARK = "placid_books_loaded"
FORMAT = "placid-seedlings-books"
VERSION = 2   # the corrected books: duplicates out, payments ahead of any sale kept as deposits
DEPOSIT = "Deposit paid ahead, no sale yet (imported)"
BY = "Placid books (import)"
NOT_RECORDED = "Not recorded"
WALK_IN = "Walk-in Customer"


class BooksError(ValueError):
    pass


def parse_upload(raw):
    """The uploaded file (gzip or plain JSON) as the books, or BooksError if it is not the cleaned books file."""
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError):
        raise BooksError("that file is not the cleaned books file")
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise BooksError("that file is not the cleaned books file (Placid books 2026.json.gz)")
    if (data.get("version") or 0) < VERSION:
        raise BooksError("that is an older copy of the books file, from before the corrections. Download Placid books 2026.json.gz again")
    for part in ("sales", "accounts", "payments"):
        if not isinstance(data.get(part), list):
            raise BooksError("the books file is incomplete")
    return data


def _ids(db, table, n):
    """n new ids for a table, taken from its sequence in one query, so rows can be written many at a time."""
    if n <= 0:
        return []
    if IS_POSTGRES:
        rows = db.all(f"SELECT nextval(pg_get_serial_sequence('{table}', 'id')) AS id FROM generate_series(1, {int(n)})")
        return [r["id"] for r in rows]
    start = (db.one(f"SELECT COALESCE(MAX(id), 0) AS m FROM {table}")["m"] or 0) + 1
    return list(range(start, start + n))


def _name_key(name):
    k = " ".join((name or "").lower().split())
    return "" if k == WALK_IN.lower() else k


def _phone_key(phone):
    digits = "".join(c for c in (phone or "") if c.isdigit())
    return "0" + digits[3:] if digits.startswith("260") and len(digits) == 12 else digits


def _status(total, paid):
    if paid >= total - 0.005:
        return "Paid"
    return "Partial Payment" if paid > 0.005 else "Unpaid"


def load(db, biz, books, now_stamp):
    """Writes the books for business biz. The caller holds the lock and commits. Returns what was written, as counts and totals."""
    # Customer accounts: an exact name and phone match, or one detail matching exactly one account, as the till does
    customers = {}            # (name_key, phone_key) -> id
    by_name, by_phone = {}, {}
    for c in db.all("SELECT id, name_key, phone_key FROM customers WHERE business_id=?", (biz,)):
        customers[(c["name_key"], c["phone_key"])] = c["id"]
    new_customers = []

    def index(nk, pk, cid):
        by_name.setdefault(nk, set()).add(cid) if nk else None
        by_phone.setdefault(pk, set()).add(cid) if pk else None

    for (nk, pk), cid in customers.items():
        index(nk, pk, cid)

    def customer(name, phone, when):
        nk, pk = _name_key(name), _phone_key(phone)
        if not nk and not pk:
            return None
        if (nk, pk) in customers:
            return customers[(nk, pk)]
        if not pk and len(by_name.get(nk, ())) == 1:
            return next(iter(by_name[nk]))
        if not nk and len(by_phone.get(pk, ())) == 1:
            return next(iter(by_phone[pk]))
        new_customers.append([name or phone, phone or "", nk, pk, when])
        cid = ("new", len(new_customers) - 1)
        customers[(nk, pk)] = cid
        index(nk, pk, cid)
        return cid

    taken = {r["invoice_no"] for r in db.all("SELECT invoice_no FROM invoices WHERE business_id=?", (biz,))}
    seq = [1]

    def number(given):
        no = given
        while not no or no in taken:
            no = f"INV-2026-{seq[0]:04d}" if not given else f"{given}-{seq[0] + 1}"
            seq[0] += 1
        taken.add(no)
        return no

    invoices, items, cash, logs = [], [], [], []   # cash rows: (direction, amount, category, reference, party, description, source, invoice index or customer, when)
    for s in books["sales"]:
        when = s["date"] + " 12:00:00"
        n = len(invoices)
        invoices.append({"no": number(s["invoice"]), "name": s["customer"] or WALK_IN, "phone": s["phone"], "cust": customer(s["customer"], s["phone"], s["date"]),
                         "total": round(s["total"], 2), "paid": round(s["total"], 2), "when": when})
        for name, amount in s["lines"]:
            items.append((n, name, round(amount, 2)))
        cash.append(("in", round(s["total"], 2), "sale", s.get("receipt", ""), s["customer"] or WALK_IN, "invoice", n, when, None))

    credit_left = []   # customers whose payments came to more than their sales: (name, amount)
    for a in books["accounts"]:
        cust = customer(a["customer"], a["phone"], a["entries"][0]["date"] if a["entries"] else "")
        open_inv, credit = [], 0.0
        for e in sorted(a["entries"], key=lambda e: (e["date"], 0 if e["kind"] == "sale" else 1)):
            when = e["date"] + " 12:00:00"
            if e["kind"] == "sale":
                n = len(invoices)
                inv = {"no": number(e["invoice"]), "name": a["customer"], "phone": a["phone"], "cust": cust, "total": round(e["amount"], 2), "paid": 0.0, "when": when}
                invoices.append(inv)
                items.append((n, "Sale on account (items not recorded)", round(e["amount"], 2)))
                if credit > 0.005:   # paid ahead of the sale
                    part = round(min(credit, inv["total"]), 2)
                    logs.append((n, 0.0, part, "Paid ahead on account (imported)", when))
                    inv["paid"], credit = part, round(credit - part, 2)
                if inv["paid"] < inv["total"] - 0.005:
                    open_inv.append(n)
            else:
                amount = round(e["amount"], 2)
                owed = sum(invoices[n]["total"] - invoices[n]["paid"] for n in open_inv)
                cash.append(("in", amount, "customer_payment", e.get("invoice", ""), a["customer"], "customer", cust, when,
                             "Payment on account (imported)" if owed > 0.005 else DEPOSIT))
                left = amount
                for n in list(open_inv):
                    inv = invoices[n]
                    part = round(min(left, inv["total"] - inv["paid"]), 2)
                    if part <= 0.005:
                        continue
                    logs.append((n, inv["paid"], round(inv["paid"] + part, 2), "Payment on account (imported)", when))
                    inv["paid"] = round(inv["paid"] + part, 2)
                    left = round(left - part, 2)
                    if inv["paid"] >= inv["total"] - 0.005:
                        open_inv.remove(n)
                    if left <= 0.005:
                        break
                credit = round(credit + max(left, 0), 2)
        if credit > 0.005:
            credit_left.append((a["customer"], credit))

    # Write customers, then invoices and their lines, then the money, many rows at a time
    cust_ids = _ids(db, "customers", len(new_customers))
    db.many("INSERT INTO customers (id, business_id, name, phone, name_key, phone_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [[cust_ids[i], biz] + c for i, c in enumerate(new_customers)])

    def cid(c):
        return cust_ids[c[1]] if isinstance(c, tuple) else c

    inv_ids = _ids(db, "invoices", len(invoices))
    db.many("""INSERT INTO invoices (id, business_id, invoice_no, kind, customer_name, customer_phone, payment_status, total, amount_paid, balance_due,
                                     created_by, created_at, customer_id) VALUES (?, ?, ?, 'SALE', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [[inv_ids[n], biz, v["no"], v["name"], v["phone"], _status(v["total"], v["paid"]), v["total"], v["paid"], round(v["total"] - v["paid"], 2),
              BY, v["when"], cid(v["cust"])] for n, v in enumerate(invoices)])
    db.many("""INSERT INTO invoice_items (invoice_id, business_id, item_code, item_name, department, batch_no, qty, unit_price, line_total)
               VALUES (?, ?, '', ?, 'General', '', 1, ?, ?)""", [[inv_ids[n], biz, name, amount, amount] for n, name, amount in items])
    db.many("""INSERT INTO payment_log (business_id, kind, ref_id, old_paid, new_paid, note, changed_by, changed_at) VALUES (?, 'sale', ?, ?, ?, ?, ?, ?)""",
            [[biz, inv_ids[n], old, new, note, BY, when] for n, old, new, note, when in logs])

    cash_rows = []
    for direction, amount, category, ref, party, source, src, when, note in cash:
        if source == "invoice":
            sid, desc = inv_ids[src], f"Invoice {invoices[src]['no']} (imported)"
        else:
            sid, desc = cid(src), note
        cash_rows.append([biz, direction, amount, NOT_RECORDED, (ref or "")[:60], category, (party or "")[:100], desc[:200], source, sid, when, BY, now_stamp])

    purchases = [p for p in books["payments"] if p["category"] == "PURCHASE"]
    proc_ids = _ids(db, "procurements", len(purchases))
    db.many("""INSERT INTO procurements (id, business_id, item_code, name, category, department, supplier_name, invoice_no, purchase_date, quantity,
                                         unit_cost, total_cost, expiry_date, amount_paid, in_inventory, supplier_id)
               VALUES (?, ?, '', ?, 'General', 'General', ?, '', ?, 1, ?, ?, '', ?, 0, NULL)""",
            [[proc_ids[i], biz, p["description"] or "Purchase", p["party"], p["date"], p["amount"], p["amount"], p["amount"]] for i, p in enumerate(purchases)])
    i = 0
    for p in books["payments"]:
        when = p["date"] + " 12:00:00"
        if p["category"] == "PURCHASE":
            cash_rows.append([biz, "out", p["amount"], NOT_RECORDED, "", "purchase", p["party"][:100], f"{p['description'] or 'Purchase'} x 1"[:200],
                              "purchase", proc_ids[i], when, BY, now_stamp])
            i += 1
        else:
            desc = p["label"] + (f": {p['description']}" if p["description"] and p["description"].lower() != p["label"].lower() else "")
            cash_rows.append([biz, "out", p["amount"], NOT_RECORDED, "", p["category"], p["party"][:100], desc[:200], "import", None, when, BY, now_stamp])
    db.many("""INSERT INTO cashbook (business_id, direction, amount, method, reference, category, party, description, source, source_id, occurred_at,
                                     recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", cash_rows)

    def one(sql):
        return db.one(sql, (biz,))
    return {
        "customers_added": len(new_customers),
        "invoices": one("SELECT COUNT(*) AS n, COALESCE(SUM(total), 0) AS total, COALESCE(SUM(balance_due), 0) AS owed FROM invoices WHERE business_id=? AND created_by='" + BY + "'"),
        "invoice_lines": one("SELECT COUNT(*) AS n FROM invoice_items i JOIN invoices v ON v.id = i.invoice_id WHERE i.business_id=? AND v.created_by='" + BY + "'")["n"],
        "money_in": one("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total FROM cashbook WHERE business_id=? AND direction='in' AND recorded_by='" + BY + "'"),
        "money_out": one("SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS total FROM cashbook WHERE business_id=? AND direction='out' AND recorded_by='" + BY + "'"),
        "purchases": one("SELECT COUNT(*) AS n, COALESCE(SUM(total_cost), 0) AS total FROM procurements WHERE business_id=? AND in_inventory=0"),
        "customers_with_deposits": len(credit_left), "deposits_total": round(sum(c for _, c in credit_left), 2),
    }


def load_rest(db, biz, books, now_stamp):
    """For books whose sales and purchases already came in through the CSV imports: writes only what the CSVs could not
    carry, the other payments (wages, transport and the like) and the money customers paid ahead that no sale has used yet.
    Sales, purchases and payments that settled a sale are left alone, so nothing is counted twice. The caller holds the
    lock and commits. Returns what was written."""
    customers, by_name, by_phone = {}, {}, {}
    for c in db.all("SELECT id, name, phone, name_key, phone_key FROM customers WHERE business_id=?", (biz,)):
        customers[(c["name_key"], c["phone_key"])] = c["id"]
        if c["name_key"]:
            by_name.setdefault(c["name_key"], set()).add(c["id"])
        if c["phone_key"]:
            by_phone.setdefault(c["phone_key"], set()).add(c["id"])
    added = []

    def customer(name, phone, when):
        nk, pk = _name_key(name), _phone_key(phone)
        if not nk and not pk:
            return None
        if (nk, pk) in customers:
            return customers[(nk, pk)]
        if len(by_name.get(nk, ())) == 1:
            return next(iter(by_name[nk]))
        if not nk and len(by_phone.get(pk, ())) == 1:
            return next(iter(by_phone[pk]))
        new_id = _ids(db, "customers", 1)[0]
        db.execute("INSERT INTO customers (id, business_id, name, phone, name_key, phone_key, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                   (new_id, biz, name or phone, phone or "", nk, pk, when))
        customers[(nk, pk)] = new_id
        added.append(new_id)
        return new_id

    rows = []
    # Deposits: replay each account in date order, sales first on a day, as load() does; what is left paid ahead at the end
    deposits = []
    for a in books["accounts"]:
        owed, credit, last = 0.0, 0.0, ""
        for e in sorted(a["entries"], key=lambda e: (e["date"], 0 if e["kind"] == "sale" else 1)):
            amount = round(e["amount"], 2)
            if e["kind"] == "sale":
                used = min(credit, amount)
                credit, owed = round(credit - used, 2), round(owed + amount - used, 2)
            else:
                pays = min(owed, amount)
                owed, credit = round(owed - pays, 2), round(credit + amount - pays, 2)
                last = e["date"]
        if credit > 0.005:
            cid = customer(a["customer"], a["phone"], last)
            deposits.append(credit)
            rows.append([biz, "in", credit, NOT_RECORDED, "", "customer_payment", (a["customer"] or "")[:100], DEPOSIT, "customer", cid,
                         last + " 12:00:00", BY, now_stamp])
    others = [p for p in books["payments"] if p["category"] != "PURCHASE"]
    for p in others:
        desc = p["label"] + (f": {p['description']}" if p["description"] and p["description"].lower() != p["label"].lower() else "")
        rows.append([biz, "out", p["amount"], NOT_RECORDED, "", p["category"], p["party"][:100], desc[:200], "import", None,
                     p["date"] + " 12:00:00", BY, now_stamp])
    db.many("""INSERT INTO cashbook (business_id, direction, amount, method, reference, category, party, description, source, source_id, occurred_at,
                                     recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", rows)
    return {
        "rest_only": True,
        "customers_added": len(added),
        "money_out": {"n": len(others), "total": round(sum(p["amount"] for p in others), 2)},
        "customers_with_deposits": len(deposits), "deposits_total": round(sum(deposits), 2),
    }
