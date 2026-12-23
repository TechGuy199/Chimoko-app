"""Database access. Postgres when DATABASE_URL is set (Vercel), a local SQLite file otherwise.

Queries are written once with ? placeholders and must work on both engines, so keep
them to plain SQL: no literal % or ? characters, and always alias aggregates.
"""
import hashlib
import inspect
import os
import re
import sqlite3
import threading
import time

DATABASE_URL = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
IS_POSTGRES = bool(DATABASE_URL)
LOCAL_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_dev.db")

if IS_POSTGRES:
    import psycopg
    from psycopg.pq import TransactionStatus
    from psycopg.rows import dict_row
    DB_ERRORS = (psycopg.Error,)
else:
    DB_ERRORS = (sqlite3.Error,)

PRIMARY_KEY = "SERIAL PRIMARY KEY" if IS_POSTGRES else "INTEGER PRIMARY KEY AUTOINCREMENT"

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS businesses (
        id {pk}, name TEXT NOT NULL, subtitle TEXT DEFAULT '', contact TEXT DEFAULT '',
        currency TEXT DEFAULT 'ZMW ', low_stock_threshold INTEGER DEFAULT 10
    )""",
    """CREATE TABLE IF NOT EXISTS users (
        id {pk}, business_id INTEGER NOT NULL, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'operator', can_sell INTEGER DEFAULT 1, can_procure INTEGER DEFAULT 1,
        can_transfer INTEGER DEFAULT 1, can_delete INTEGER DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS departments (
        id {pk}, business_id INTEGER NOT NULL, name TEXT NOT NULL, UNIQUE (business_id, name)
    )""",
    # The managed list of inventory categories shown as tiles. An item keeps its category by name, so the
    # name is what links the two. A name with the word seed or seeds marks a seed category (counted in packs).
    """CREATE TABLE IF NOT EXISTS categories (
        id {pk}, business_id INTEGER NOT NULL, name TEXT NOT NULL, UNIQUE (business_id, name)
    )""",
    """CREATE TABLE IF NOT EXISTS products (
        id {pk}, business_id INTEGER NOT NULL, item_code TEXT NOT NULL, name TEXT NOT NULL,
        category TEXT DEFAULT '', department TEXT DEFAULT 'General', batch_no TEXT DEFAULT '', date_planted TEXT DEFAULT '',
        quantity INTEGER NOT NULL DEFAULT 0, unit_cost DOUBLE PRECISION NOT NULL DEFAULT 0, price DOUBLE PRECISION NOT NULL DEFAULT 0,
        supplier_name TEXT DEFAULT '', invoice_no TEXT DEFAULT '', purchase_date TEXT DEFAULT '', expiry_date TEXT DEFAULT '',
        UNIQUE (business_id, item_code)
    )""",
    """CREATE TABLE IF NOT EXISTS pos_products (
        id {pk}, business_id INTEGER NOT NULL, item_code TEXT NOT NULL, name TEXT NOT NULL,
        category TEXT DEFAULT '', department TEXT DEFAULT 'General', batch_no TEXT DEFAULT '', date_planted TEXT DEFAULT '',
        quantity INTEGER NOT NULL DEFAULT 0, price DOUBLE PRECISION NOT NULL DEFAULT 0,
        UNIQUE (business_id, item_code)
    )""",
    """CREATE TABLE IF NOT EXISTS procurements (
        id {pk}, business_id INTEGER NOT NULL, item_code TEXT, name TEXT, category TEXT, department TEXT,
        supplier_name TEXT, invoice_no TEXT, purchase_date TEXT, quantity INTEGER,
        unit_cost DOUBLE PRECISION, total_cost DOUBLE PRECISION, expiry_date TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS invoices (
        id {pk}, business_id INTEGER NOT NULL, invoice_no TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'SALE',
        customer_name TEXT, customer_phone TEXT, payment_status TEXT,
        total DOUBLE PRECISION NOT NULL DEFAULT 0, amount_paid DOUBLE PRECISION NOT NULL DEFAULT 0,
        balance_due DOUBLE PRECISION NOT NULL DEFAULT 0, created_by TEXT, created_at TEXT,
        UNIQUE (business_id, invoice_no)
    )""",
    """CREATE TABLE IF NOT EXISTS invoice_items (
        id {pk}, invoice_id INTEGER NOT NULL, business_id INTEGER NOT NULL, item_code TEXT, item_name TEXT,
        department TEXT, batch_no TEXT, qty INTEGER NOT NULL,
        unit_price DOUBLE PRECISION NOT NULL DEFAULT 0, line_total DOUBLE PRECISION NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS employees (
        id {pk}, business_id INTEGER NOT NULL, full_name TEXT NOT NULL, nrc_number TEXT NOT NULL,
        basic_salary DOUBLE PRECISION NOT NULL DEFAULT 0, employment_type TEXT DEFAULT 'Permanent', address TEXT DEFAULT '',
        age INTEGER, start_date TEXT DEFAULT '', expected_days_week INTEGER DEFAULT 5
    )""",
    """CREATE TABLE IF NOT EXISTS hr_settings (
        business_id INTEGER PRIMARY KEY, non_working_days TEXT NOT NULL, napsa_pct DOUBLE PRECISION NOT NULL,
        nhima_pct DOUBLE PRECISION NOT NULL, napsa_bearer TEXT NOT NULL, nhima_bearer TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS payroll (
        id {pk}, business_id INTEGER NOT NULL, employee_id INTEGER, employee_name TEXT NOT NULL, pay_month TEXT NOT NULL,
        basic_salary DOUBLE PRECISION NOT NULL, expected_days DOUBLE PRECISION NOT NULL, worked_days DOUBLE PRECISION NOT NULL,
        calculated_basic DOUBLE PRECISION NOT NULL, bonuses_json TEXT NOT NULL, deductions_json TEXT NOT NULL,
        napsa_amt DOUBLE PRECISION NOT NULL DEFAULT 0, nhima_amt DOUBLE PRECISION NOT NULL DEFAULT 0,
        employer_napsa DOUBLE PRECISION NOT NULL DEFAULT 0, employer_nhima DOUBLE PRECISION NOT NULL DEFAULT 0,
        net_payable DOUBLE PRECISION NOT NULL, created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS payment_log (
        id {pk}, business_id INTEGER NOT NULL, kind TEXT NOT NULL, ref_id INTEGER NOT NULL,
        old_paid DOUBLE PRECISION NOT NULL, new_paid DOUBLE PRECISION NOT NULL, note TEXT DEFAULT '',
        changed_by TEXT, changed_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS customers (
        id {pk}, business_id INTEGER NOT NULL, name TEXT NOT NULL, phone TEXT DEFAULT '',
        name_key TEXT NOT NULL, phone_key TEXT NOT NULL, created_at TEXT,
        UNIQUE (business_id, name_key, phone_key)
    )""",
    # Name/phone spellings of accounts that were merged away, so later sales typed that way still find the kept account
    """CREATE TABLE IF NOT EXISTS customer_aliases (
        id {pk}, business_id INTEGER NOT NULL, name_key TEXT NOT NULL, phone_key TEXT NOT NULL, customer_id INTEGER NOT NULL,
        UNIQUE (business_id, name_key, phone_key)
    )""",
    # In-app alerts. for_user_id is the one user it is for, or NULL when it is for the business's admins.
    # wa_status records what happened to the WhatsApp copy: sent, failed, or skipped (with the reason in wa_error).
    """CREATE TABLE IF NOT EXISTS notifications (
        id {pk}, business_id INTEGER NOT NULL, for_user_id INTEGER, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT DEFAULT '',
        link TEXT DEFAULT '', created_at TEXT, read_at TEXT, wa_status TEXT DEFAULT '', wa_error TEXT DEFAULT ''
    )""",
    # An operator asking an admin to allow one action on one item that their account cannot normally do
    """CREATE TABLE IF NOT EXISTS permission_requests (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT NOT NULL, action TEXT NOT NULL,
        item_id INTEGER NOT NULL, item_name TEXT NOT NULL, reason TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT, decided_by TEXT, decided_at TEXT, expires_at TEXT
    )""",
    # The permanent record of an invoice that was deleted: what it held (as it was), who deleted it, who allowed it and why.
    # Nothing deletes from this table except a full reset of the app.
    """CREATE TABLE IF NOT EXISTS deleted_invoices (
        id {pk}, business_id INTEGER NOT NULL, invoice_no TEXT NOT NULL, kind TEXT, customer_name TEXT, customer_phone TEXT,
        payment_status TEXT, total DOUBLE PRECISION NOT NULL DEFAULT 0, amount_paid DOUBLE PRECISION NOT NULL DEFAULT 0,
        balance_due DOUBLE PRECISION NOT NULL DEFAULT 0, created_by TEXT, created_at TEXT, items_json TEXT DEFAULT '[]',
        payments_json TEXT DEFAULT '[]', stock_note TEXT DEFAULT '', reason TEXT NOT NULL, deleted_by TEXT NOT NULL,
        approved_by TEXT DEFAULT '', request_id INTEGER, deleted_at TEXT
    )""",
    # Greenhouse: every time seed packs are sown and the seedlings listed for sale. Keeps the germination
    # estimate and cost assumptions that were used, so a batch can be looked back on later.
    """CREATE TABLE IF NOT EXISTS seedling_batches (
        id {pk}, business_id INTEGER NOT NULL, seed_item_id INTEGER, seed_code TEXT NOT NULL, seed_name TEXT NOT NULL,
        pos_code TEXT NOT NULL, seedling_name TEXT NOT NULL, packs INTEGER NOT NULL, seeds_per_pack INTEGER NOT NULL,
        seeds_sown INTEGER NOT NULL, germination_pct DOUBLE PRECISION NOT NULL, seed_unit_cost DOUBLE PRECISION NOT NULL,
        seedlings INTEGER NOT NULL, cost_per_seedling DOUBLE PRECISION NOT NULL, selling_price DOUBLE PRECISION NOT NULL,
        created_by TEXT, created_at TEXT
    )""",
    # Every manual stock correction: an item removed from the POS (disease, damage, mortality...) or an inventory
    # quantity corrected by hand. kind is 'pos_removal' or 'inventory_edit'. delta is negative for a decrease.
    """CREATE TABLE IF NOT EXISTS stock_adjustments (
        id {pk}, business_id INTEGER NOT NULL, kind TEXT NOT NULL, item_code TEXT NOT NULL, item_name TEXT NOT NULL, department TEXT DEFAULT '',
        quantity_before INTEGER NOT NULL, quantity_after INTEGER NOT NULL, delta INTEGER NOT NULL, reason TEXT DEFAULT '', note TEXT DEFAULT '',
        pos_product_id INTEGER, product_id INTEGER, created_by TEXT, created_at TEXT
    )""",
    # Supplier accounts, opened from the supplier named on a purchase. They work like customer accounts: aliases remember the spellings
    # of accounts that were merged away, and distinct pairs are ones an admin said are different suppliers.
    """CREATE TABLE IF NOT EXISTS suppliers (
        id {pk}, business_id INTEGER NOT NULL, name TEXT NOT NULL, phone TEXT DEFAULT '',
        name_key TEXT NOT NULL, phone_key TEXT NOT NULL, created_at TEXT,
        UNIQUE (business_id, name_key, phone_key)
    )""",
    """CREATE TABLE IF NOT EXISTS supplier_aliases (
        id {pk}, business_id INTEGER NOT NULL, name_key TEXT NOT NULL, phone_key TEXT NOT NULL, supplier_id INTEGER NOT NULL,
        UNIQUE (business_id, name_key, phone_key)
    )""",
    """CREATE TABLE IF NOT EXISTS supplier_distinct (
        id {pk}, business_id INTEGER NOT NULL, low_id INTEGER NOT NULL, high_id INTEGER NOT NULL,
        UNIQUE (business_id, low_id, high_id)
    )""",
    # Every payment made to a supplier: how it was paid and the receipt or reference number. A negative amount is a correction.
    # allocations say which purchases a payment settled (oldest first for a lump sum).
    """CREATE TABLE IF NOT EXISTS supplier_payments (
        id {pk}, business_id INTEGER NOT NULL, supplier_id INTEGER NOT NULL, amount DOUBLE PRECISION NOT NULL, method TEXT NOT NULL,
        reference TEXT DEFAULT '', paid_on TEXT, note TEXT DEFAULT '', recorded_by TEXT, recorded_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS supplier_payment_allocations (
        id {pk}, business_id INTEGER NOT NULL, payment_id INTEGER NOT NULL, procurement_id INTEGER NOT NULL, amount DOUBLE PRECISION NOT NULL
    )""",
    # Greenhouse planting records. seedlings is the number expected to be ready (seeds planted less the expected mortality),
    # or the real count once the batch is marked ready. pos_code is the code the batch is sold under in the POS.
    """CREATE TABLE IF NOT EXISTS plantings (
        id {pk}, business_id INTEGER NOT NULL, seed_item_id INTEGER, seed_code TEXT NOT NULL, seed_name TEXT NOT NULL,
        name TEXT NOT NULL, department TEXT DEFAULT 'General', batch_no TEXT DEFAULT '', source TEXT NOT NULL DEFAULT 'inventory',
        seeds_planted INTEGER NOT NULL, packs_used INTEGER NOT NULL DEFAULT 0, loose_delta INTEGER NOT NULL DEFAULT 0,
        seeds_per_pack INTEGER, mortality_pct DOUBLE PRECISION NOT NULL DEFAULT 0, seedlings INTEGER NOT NULL,
        seed_unit_cost DOUBLE PRECISION NOT NULL DEFAULT 0, cost_per_seedling DOUBLE PRECISION NOT NULL DEFAULT 0,
        price DOUBLE PRECISION NOT NULL DEFAULT 0, planted_on TEXT, ready_on TEXT, actual_ready_on TEXT,
        pos_code TEXT DEFAULT '', released INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '', created_by TEXT, created_at TEXT
    )""",
    # A customer's order for seedlings from a batch. It holds the stock straight away but becomes a sale only on collection, with approval.
    """CREATE TABLE IF NOT EXISTS preorders (
        id {pk}, business_id INTEGER NOT NULL, planting_id INTEGER NOT NULL, customer_name TEXT NOT NULL, customer_phone TEXT DEFAULT '',
        qty INTEGER NOT NULL, unit_price DOUBLE PRECISION NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending', note TEXT DEFAULT '',
        created_by TEXT, created_at TEXT, collected_by TEXT, approved_by TEXT, collected_at TEXT, invoice_id INTEGER, cancelled_at TEXT
    )""",
    # Pairs an admin has confirmed are different people, so they stop being suggested as duplicates
    """CREATE TABLE IF NOT EXISTS customer_distinct (
        id {pk}, business_id INTEGER NOT NULL, low_id INTEGER NOT NULL, high_id INTEGER NOT NULL,
        UNIQUE (business_id, low_id, high_id)
    )""",
    # Accounts: every movement of money into or out of the business, one row each, written in the same transaction as the
    # sale, payment, purchase or payslip it belongs to. direction is 'in' or 'out'; a negative amount corrects an earlier
    # entry in the same direction. source/source_id point back at what it came from ('invoice', 'purchase', 'supplier_payment',
    # 'customer', 'payslip'), or 'manual' for income and expenses entered on the Accounts page itself.
    """CREATE TABLE IF NOT EXISTS cashbook (
        id {pk}, business_id INTEGER NOT NULL, direction TEXT NOT NULL, amount DOUBLE PRECISION NOT NULL, method TEXT NOT NULL,
        reference TEXT DEFAULT '', category TEXT NOT NULL, party TEXT DEFAULT '', description TEXT DEFAULT '',
        source TEXT DEFAULT '', source_id INTEGER, occurred_at TEXT NOT NULL, recorded_by TEXT, recorded_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS cashbook_by_date ON cashbook (business_id, occurred_at)",
    # Daily activities. A plot is a work station (a greenhouse block, a field, a nursery bench) in a department, with workers from the
    # payroll assigned to it. An activity is one thing a worker did there on a day; the plot's and worker's names are kept with it,
    # so the record still reads right after a plot is renamed or a worker leaves. active = 0 is a plot taken out of use.
    """CREATE TABLE IF NOT EXISTS plots (
        id {pk}, business_id INTEGER NOT NULL, department TEXT NOT NULL, name TEXT NOT NULL, notes TEXT DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS plot_workers (
        id {pk}, business_id INTEGER NOT NULL, plot_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, UNIQUE (plot_id, employee_id)
    )""",
    """CREATE TABLE IF NOT EXISTS activities (
        id {pk}, business_id INTEGER NOT NULL, plot_id INTEGER, plot_name TEXT NOT NULL, department TEXT DEFAULT '', work_date TEXT NOT NULL,
        employee_id INTEGER, worker_name TEXT NOT NULL, period TEXT NOT NULL, description TEXT NOT NULL, tools TEXT DEFAULT '',
        product TEXT DEFAULT '', product_qty DOUBLE PRECISION, product_unit TEXT DEFAULT '', work_done TEXT DEFAULT '',
        recorded_by TEXT, recorded_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS activities_by_day ON activities (business_id, work_date)",
    # Accounts: what was really held in each balance (Cash, Bank, Airtel Money, MTN Money) when the owner counted it, and what the
    # app expected it to be at that moment (NULL the first time). The latest count of each is where its balance starts from.
    """CREATE TABLE IF NOT EXISTS money_balances (
        id {pk}, business_id INTEGER NOT NULL, account TEXT NOT NULL, amount DOUBLE PRECISION NOT NULL, as_of TEXT NOT NULL,
        last_id INTEGER, expected DOUBLE PRECISION, set_by TEXT, set_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS cashbook_by_source ON cashbook (business_id, source, source_id)",
    # Planting by tray: who planted how many trays of a planting. A planting can have several rows, one per employee. A casual worker is paid
    # for the trays (see payroll): paid_payslip_id is the payslip that paid a row, so a tray is paid once, and deleting that payslip frees it.
    # The employee's name is kept with the row, so it still reads right after they are removed.
    """CREATE TABLE IF NOT EXISTS planting_trays (
        id {pk}, business_id INTEGER NOT NULL, planting_id INTEGER NOT NULL, employee_id INTEGER, employee_name TEXT NOT NULL,
        trays DOUBLE PRECISION NOT NULL, paid_payslip_id INTEGER, created_by TEXT, created_at TEXT
    )""",
    # The kinds of seedling tray the business plants in (Big, Small...), set under HR Settings: how many holes one has and what a casual
    # worker is paid for planting one. active = 0 is a kind no longer used: it is kept for the trays already planted in it.
    """CREATE TABLE IF NOT EXISTS tray_types (
        id {pk}, business_id INTEGER NOT NULL, name TEXT NOT NULL, holes INTEGER, rate DOUBLE PRECISION NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT
    )""",
    # A photo (or PDF) of a supplier's receipt, scanned to log the purchases on it. data is the file, base64. read is what was read from it
    # (by Gemini, or nothing when it was typed in by hand), as JSON. status: 'open' until its purchases are saved, then 'saved'. An open
    # scan never saved is cleared after a week. The purchases saved from it point back at it (procurements.receipt_id).
    """CREATE TABLE IF NOT EXISTS receipt_scans (
        id {pk}, business_id INTEGER NOT NULL, data TEXT NOT NULL, mime TEXT NOT NULL, read TEXT, read_by TEXT, status TEXT NOT NULL DEFAULT 'open',
        created_by TEXT, created_at TEXT, saved_at TEXT
    )""",
    # The assistant (Gemini). Each person's recent conversation with it, so a chat carries on; kept 30 days, or until they start a new chat.
    """CREATE TABLE IF NOT EXISTS assistant_messages (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT
    )""",
    # What a person used of the assistant on a day (questions asked, voice clips heard or spoken, tokens), counted against the daily limits.
    """CREATE TABLE IF NOT EXISTS assistant_usage (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL, questions INTEGER NOT NULL DEFAULT 0,
        voice INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
        UNIQUE (business_id, user_id, day)
    )""",
    # Something the assistant prepared (a sale, a pre-order, a payment...) and is waiting for its person to press Confirm on. request is
    # what will be sent to the app's own page for it (path and form), summary what the person was shown, kept so the card can be shown again.
    # status is pending, running, done, failed, cancelled or expired. Nothing happens until Confirm, and then only once.
    """CREATE TABLE IF NOT EXISTS assistant_actions (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, kind TEXT NOT NULL, request TEXT NOT NULL, summary TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', created_at TEXT, expires_at TEXT, decided_at TEXT, result TEXT DEFAULT '', link TEXT DEFAULT ''
    )""",
    # One row for every request the assistant answered, to follow its cost: who, when, what kind (a question to Gemini, one the app answered
    # itself, the evening brief, a recording heard, an answer spoken), the model, how many calls it took, what was sent and the tokens Google counted.
    """CREATE TABLE IF NOT EXISTS assistant_calls (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, created_at TEXT NOT NULL, kind TEXT NOT NULL, model TEXT DEFAULT '',
        rounds INTEGER NOT NULL DEFAULT 0, chars_sent INTEGER NOT NULL DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0,
        output_tokens INTEGER NOT NULL DEFAULT 0, cached_tokens INTEGER NOT NULL DEFAULT 0
    )""",
    # A sale made on a device with no connection, uploaded later: its key (made on the device, so an upload repeated after a dropped
    # connection is recognised and never recorded twice) and the invoice it became.
    """CREATE TABLE IF NOT EXISTS offline_uploads (
        id {pk}, business_id INTEGER NOT NULL, upload_key TEXT NOT NULL, invoice_id INTEGER, created_by TEXT, created_at TEXT,
        UNIQUE (business_id, upload_key)
    )""",
    # What the assistant was asked to remember: a person's own preference (user_id set) or one for the whole business (user_id NULL, only
    # from an admin). It is part of what the assistant is told with every question; each can be seen and deleted in the panel and in Settings.
    """CREATE TABLE IF NOT EXISTS assistant_memory (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER, note TEXT NOT NULL, created_by TEXT, created_at TEXT
    )""",
    # How the assistant's restock advice treats one item, as an admin told it: days of stock to keep (NULL = the business's), never to
    # suggest it, or a supplier to buy it from. item_key is "code:" and the item code for stock, or "plant:" and the plant for seedlings.
    """CREATE TABLE IF NOT EXISTS stock_preferences (
        id {pk}, business_id INTEGER NOT NULL, item_key TEXT NOT NULL, item_name TEXT NOT NULL, cover_days INTEGER,
        never_suggest INTEGER NOT NULL DEFAULT 0, supplier TEXT DEFAULT '', set_by TEXT, set_at TEXT, UNIQUE (business_id, item_key)
    )""",
    # A customer asking for something we do not have: never stocked, out of stock, or not planted. item_code is set when it is an item
    # we know (inventory, the POS or a planted plant), so its stock can be shown. quantity NULL = not said. follow_up_on is the day an
    # admin is reminded to follow it up, reminded_at when that alert went (cleared when the day changes). status is open, fulfilled or
    # dropped; a request is closed, never deleted. source is 'page' or 'assistant'.
    """CREATE TABLE IF NOT EXISTS customer_requests (
        id {pk}, business_id INTEGER NOT NULL, customer_name TEXT NOT NULL, customer_phone TEXT DEFAULT '', item_name TEXT NOT NULL,
        item_code TEXT DEFAULT '', quantity INTEGER, note TEXT DEFAULT '', follow_up_on TEXT NOT NULL, reminded_at TEXT,
        status TEXT NOT NULL DEFAULT 'open', outcome TEXT DEFAULT '', closed_by TEXT, closed_at TEXT, source TEXT NOT NULL DEFAULT 'page',
        created_by TEXT, created_at TEXT
    )""",
    # A day (or half day) an employee was absent: their salary for a pay period is worked out from the working days less these
    """CREATE TABLE IF NOT EXISTS employee_absences (
        id {pk}, business_id INTEGER NOT NULL, employee_id INTEGER NOT NULL, day TEXT NOT NULL, days DOUBLE PRECISION NOT NULL DEFAULT 1,
        reason TEXT DEFAULT '', recorded_by TEXT, recorded_at TEXT
    )""",
    # What happened to a request, oldest first: logged, a follow-up moved, a note, the item arrived (bought or planted), closed or reopened
    """CREATE TABLE IF NOT EXISTS customer_request_log (
        id {pk}, business_id INTEGER NOT NULL, request_id INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT DEFAULT '', created_by TEXT, created_at TEXT
    )""",
    # A business's Google Drive for backups (one row per business): the Google account, the refresh token and the current access token
    # (both encrypted), the backup folder the app made there, whether the nightly backup runs, and how the last one went. Never backed up itself.
    """CREATE TABLE IF NOT EXISTS drive_links (
        id {pk}, business_id INTEGER NOT NULL UNIQUE, email TEXT DEFAULT '', refresh_token TEXT, access_token TEXT, access_until INTEGER,
        folder_id TEXT, auto INTEGER NOT NULL DEFAULT 1, connected_by TEXT, connected_at TEXT, last_at TEXT, last_by TEXT, last_files INTEGER,
        last_error TEXT DEFAULT '', last_error_at TEXT, auto_day TEXT
    )""",
    # The id in Drive of each file and subfolder a backup saved, by its path in the backup folder, so the next backup replaces it
    """CREATE TABLE IF NOT EXISTS drive_files (
        id {pk}, business_id INTEGER NOT NULL, path TEXT NOT NULL, file_id TEXT NOT NULL
    )""",
    # Drive B: a second Google account a business can back up to as well, the same as drive_links and drive_files (which stay Drive A,
    # so a business connected before Drive B existed carries on unchanged). Never backed up itself.
    """CREATE TABLE IF NOT EXISTS drive_links_b (
        id {pk}, business_id INTEGER NOT NULL UNIQUE, email TEXT DEFAULT '', refresh_token TEXT, access_token TEXT, access_until INTEGER,
        folder_id TEXT, auto INTEGER NOT NULL DEFAULT 1, connected_by TEXT, connected_at TEXT, last_at TEXT, last_by TEXT, last_files INTEGER,
        last_error TEXT DEFAULT '', last_error_at TEXT, auto_day TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS drive_files_b (
        id {pk}, business_id INTEGER NOT NULL, path TEXT NOT NULL, file_id TEXT NOT NULL
    )""",
    # A phone or computer that asked for push notifications (Settings): where the browser's push service takes them, and its keys
    """CREATE TABLE IF NOT EXISTS push_subscriptions (
        id {pk}, business_id INTEGER NOT NULL, user_id INTEGER NOT NULL, endpoint TEXT NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL,
        device TEXT DEFAULT '', created_at TEXT, last_sent_at TEXT
    )""",
    # Which version of the start-up work (the schema above, its migrations and the app's one-off repairs) has been run
    "CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)",
]

# What the pages look things up by, so they stay quick as the records grow. Made after the migrations in init_schema, as some
# of these columns are added by them.
INDEXES = [
    "CREATE INDEX IF NOT EXISTS invoices_by_date ON invoices (business_id, created_at)",
    "CREATE INDEX IF NOT EXISTS invoices_by_customer ON invoices (business_id, customer_id)",
    "CREATE INDEX IF NOT EXISTS invoice_items_by_invoice ON invoice_items (invoice_id)",
    "CREATE INDEX IF NOT EXISTS invoice_items_by_code ON invoice_items (business_id, item_code)",
    "CREATE INDEX IF NOT EXISTS procurements_by_date ON procurements (business_id, purchase_date)",
    "CREATE INDEX IF NOT EXISTS procurements_by_supplier ON procurements (business_id, supplier_id)",
    "CREATE INDEX IF NOT EXISTS payment_log_by_record ON payment_log (business_id, kind, ref_id)",
    "CREATE INDEX IF NOT EXISTS customers_by_phone ON customers (business_id, phone_key)",
    "CREATE INDEX IF NOT EXISTS supplier_payments_by_supplier ON supplier_payments (business_id, supplier_id)",
    "CREATE INDEX IF NOT EXISTS allocations_by_payment ON supplier_payment_allocations (payment_id)",
    "CREATE INDEX IF NOT EXISTS allocations_by_purchase ON supplier_payment_allocations (procurement_id)",
    "CREATE INDEX IF NOT EXISTS preorders_by_planting ON preorders (business_id, planting_id)",
    "CREATE INDEX IF NOT EXISTS plantings_by_business ON plantings (business_id, ready_on)",
    "CREATE INDEX IF NOT EXISTS notifications_by_business ON notifications (business_id, read_at)",
    "CREATE INDEX IF NOT EXISTS stock_adjustments_by_date ON stock_adjustments (business_id, created_at)",
    "CREATE INDEX IF NOT EXISTS payroll_by_employee ON payroll (business_id, employee_id)",
    "CREATE INDEX IF NOT EXISTS money_balances_by_account ON money_balances (business_id, account)",
    "CREATE INDEX IF NOT EXISTS invoices_by_collection ON invoices (business_id, collect_on)",
    "CREATE INDEX IF NOT EXISTS invoices_by_delivery ON invoices (business_id, deliver_on)",
    "CREATE INDEX IF NOT EXISTS assistant_messages_by_user ON assistant_messages (business_id, user_id, id)",
    "CREATE INDEX IF NOT EXISTS assistant_actions_by_user ON assistant_actions (business_id, user_id, status)",
    "CREATE INDEX IF NOT EXISTS customer_requests_by_status ON customer_requests (business_id, status, follow_up_on)",
    "CREATE INDEX IF NOT EXISTS employee_absences_by_employee ON employee_absences (business_id, employee_id, day)",
    "CREATE UNIQUE INDEX IF NOT EXISTS drive_files_by_path ON drive_files (business_id, path)",
    "CREATE UNIQUE INDEX IF NOT EXISTS drive_files_b_by_path ON drive_files_b (business_id, path)",
    "CREATE UNIQUE INDEX IF NOT EXISTS push_subscriptions_by_endpoint ON push_subscriptions (endpoint)",
    "CREATE INDEX IF NOT EXISTS push_subscriptions_by_user ON push_subscriptions (business_id, user_id)",
    "CREATE INDEX IF NOT EXISTS customer_request_log_by_request ON customer_request_log (business_id, request_id)",
    "CREATE INDEX IF NOT EXISTS planting_trays_by_planting ON planting_trays (business_id, planting_id)",
    "CREATE INDEX IF NOT EXISTS planting_trays_by_employee ON planting_trays (business_id, employee_id, paid_payslip_id)",
    "CREATE INDEX IF NOT EXISTS assistant_memory_by_business ON assistant_memory (business_id, user_id)",
    "CREATE INDEX IF NOT EXISTS assistant_calls_by_day ON assistant_calls (business_id, created_at)",
]

# --- Postgres connections, kept between requests ---
# Opening a connection to a hosted Postgres costs several network round trips (and an encryption handshake), often more than
# the queries a page runs. So a connection is kept when a request finishes and handed to the next one on the same thread,
# for as long as it is in steady use. Before it is kept, anything left open is rolled back, so no request ever sees another's
# unfinished work and no transaction sits open between requests. A kept connection the server has closed meanwhile is
# noticed on its first query and replaced, once. Server-side prepared statements are off, so connection poolers in front
# of the database work too.
KEEP_FOR = 120   # seconds a connection may sit unused and still be handed on
_kept = threading.local()


def _connect():
    options = {"connect_timeout": 10, "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3}
    if os.name != "nt":
        options["tcp_user_timeout"] = 15000   # a connection that silently died fails within 15 s instead of hanging
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, prepare_threshold=None, **options)


def _usable(conn):
    return not conn.closed and not conn.broken


def _take_connection():
    """A kept connection if there is a fresh one, otherwise a new one: (connection, whether it was kept)."""
    conn, since = getattr(_kept, "conn", None), getattr(_kept, "since", 0.0)
    _kept.conn = None
    if conn is not None:
        if _usable(conn) and time.monotonic() - since < KEEP_FOR and conn.info.transaction_status == TransactionStatus.IDLE:
            return conn, True
        _close_quietly(conn)
    return _connect(), False


def _keep_connection(conn):
    if not _usable(conn):
        _close_quietly(conn)
        return
    try:
        if conn.info.transaction_status != TransactionStatus.IDLE:
            conn.rollback()
    except DB_ERRORS:
        _close_quietly(conn)
        return
    if getattr(_kept, "conn", None) is not None:
        _close_quietly(conn)   # one is kept already (a second connection opened during the same request)
        return
    _kept.conn, _kept.since = conn, time.monotonic()


def _close_quietly(conn):
    try:
        conn.close()
    except DB_ERRORS:
        pass


# Every table holding one business's records, read from the schema above so a table added later is never missed
BUSINESS_TABLES = [
    re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", statement).group(1)
    for statement in SCHEMA if "CREATE TABLE" in statement and "business_id INTEGER" in statement
]


class Database:
    def __init__(self):
        self.untried = False
        if IS_POSTGRES:
            self.conn, self.untried = _take_connection()
        else:
            self.conn = sqlite3.connect(LOCAL_DB)
            self.conn.row_factory = sqlite3.Row

    def execute(self, sql, params=()):
        if IS_POSTGRES:
            sql = sql.replace("?", "%s")
            if self.untried:
                # The first query on a kept connection: if the server closed it while it sat unused, nothing has been
                # done on it yet, so a new connection can simply run the same query
                self.untried = False
                try:
                    return self._run(sql, params)
                except psycopg.OperationalError:
                    _close_quietly(self.conn)
                    self.conn = _connect()
        return self._run(sql, params)

    def _run(self, sql, params):
        cur = self.conn.cursor()
        cur.execute(sql, tuple(params))
        return cur

    def all(self, sql, params=()):
        return [dict(row) for row in self.execute(sql, params).fetchall()]

    def one(self, sql, params=()):
        row = self.execute(sql, params).fetchone()
        return dict(row) if row else None

    def many(self, sql, rows):
        """Runs one statement for many rows in one go (a restore puts back thousands)."""
        if IS_POSTGRES:
            sql = sql.replace("?", "%s")
        cur = self.conn.cursor()
        cur.executemany(sql, [tuple(r) for r in rows])
        cur.close()

    def insert(self, sql, params=()):
        """Runs an INSERT and returns the new row's id."""
        cur = self.execute(sql + " RETURNING id", params)
        new_id = cur.fetchone()["id"]
        cur.close()
        return new_id

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        if IS_POSTGRES:
            _keep_connection(self.conn)
        else:
            self.conn.close()


def delete_business(db, biz):
    """Deletes one business with every record and user account it has. The caller commits."""
    for table in BUSINESS_TABLES:
        db.execute(f"DELETE FROM {table} WHERE business_id=?", (biz,))
    db.execute("DELETE FROM businesses WHERE id=?", (biz,))


# A full backup holds every table of the business except these: the Google Drive connections (Drive A and Drive B) and their
# file ids, and the phones that asked for push notifications. A restore leaves them as they are, so the Drive backups carry on.
FULL_BACKUP_SKIP = ("drive_links", "drive_files", "drive_links_b", "drive_files_b", "push_subscriptions")
FULL_BACKUP_FORMAT = "placid-seedlings-full-backup"
FULL_BACKUP_TABLES = [t for t in BUSINESS_TABLES if t not in FULL_BACKUP_SKIP]


def table_columns(db, table):
    cursor = db.execute(f"SELECT * FROM {table} LIMIT 0")
    columns = [d[0] for d in cursor.description]
    cursor.close()
    return columns


def export_business(db, biz, made_at=""):
    """Everything one business has, logins included (password hashes, never passwords), as one dict a restore can put back."""
    business = db.one("SELECT * FROM businesses WHERE id=?", (biz,))
    tables = {}
    for table in FULL_BACKUP_TABLES:
        order = "id" if "id" in table_columns(db, table) else "1"
        tables[table] = db.all(f"SELECT * FROM {table} WHERE business_id=? ORDER BY {order}", (biz,))
    return {"format": FULL_BACKUP_FORMAT, "version": 1, "made_at": made_at, "business": business, "tables": tables}


class RestoreError(Exception):
    pass


def restore_business(db, biz, data):
    """Replaces every record of business biz with what a full backup holds, in one transaction: all of it goes back, or none.
    The backup's own ids are kept, so links between records stay right; its business id becomes biz. Columns the backup has
    that this version lacks are left out, and columns it lacks take their defaults. The caller commits; on an error it rolls back."""
    if not isinstance(data, dict) or data.get("format") != FULL_BACKUP_FORMAT or not isinstance(data.get("tables"), dict):
        raise RestoreError("This is not a full backup file from this app. Use the file called Full backup.json.")
    if IS_POSTGRES:
        db.execute("SELECT pg_advisory_xact_lock(733102)")
    counts = {}
    for table in FULL_BACKUP_TABLES:
        db.execute(f"DELETE FROM {table} WHERE business_id=?", (biz,))
    for table in FULL_BACKUP_TABLES:
        rows = data["tables"].get(table) or []
        if not isinstance(rows, list) or not rows:
            continue
        have = table_columns(db, table)
        columns = [c for c in have if c != "business_id" and any(c in r for r in rows if isinstance(r, dict))]
        if not all(isinstance(r, dict) for r in rows):
            raise RestoreError(f"The backup's {table} records are damaged.")
        names = ", ".join(columns + ["business_id"])
        marks = ", ".join("?" for _ in range(len(columns) + 1))
        db.many(f"INSERT INTO {table} ({names}) VALUES ({marks})", [[r.get(c) for c in columns] + [biz] for r in rows])
        counts[table] = len(rows)
        if IS_POSTGRES and "id" in have:
            db.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), GREATEST((SELECT MAX(id) FROM {table}), 1))")
    business = data.get("business")
    if isinstance(business, dict):
        have = table_columns(db, "businesses")
        columns = [c for c in have if c != "id" and c in business]
        if columns:
            db.execute(f"UPDATE businesses SET {', '.join(c + '=?' for c in columns)} WHERE id=?", [business[c] for c in columns] + [biz])
    return counts


def add_column(db, table, column, definition):
    """Adds a column to a table created by an earlier version, if it is not there yet."""
    if IS_POSTGRES:
        db.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}")
    elif column not in [row["name"] for row in db.all(f"PRAGMA table_info({table})")]:
        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


# Money moved from a customer's pre-payment onto their invoices starts with these words in the cashbook; it is not new money, so no receipt
NO_RECEIPT_PREFIX = "Payment on account from money paid ahead"


def receipt_label(number):
    return f"RCT-{number:05d}"


def init_schema():
    db = Database()
    try:
        for statement in SCHEMA:
            db.execute(statement.replace("{pk}", PRIMARY_KEY))
        # Purchases recorded before payments were tracked are treated as paid in full
        add_column(db, "procurements", "amount_paid", "DOUBLE PRECISION")
        db.execute("UPDATE procurements SET amount_paid = total_cost WHERE amount_paid IS NULL")
        add_column(db, "invoices", "customer_id", "INTEGER")
        # The business's tax details, printed under its name on invoices, receipts and statements. NULL means never set,
        # so the one-time fill below runs once: once saved in Settings (even blank) the values are the business's own.
        add_column(db, "businesses", "tpin", "TEXT")
        add_column(db, "businesses", "registered_name", "TEXT")
        add_column(db, "businesses", "address", "TEXT")
        # Placid Seedlings' details from its ZRA TPIN registration certificate (issued 14 Oct 2026) and the client's marked-up
        # invoice (Dec 2026): filled in once (zra_filled), only where the field is empty, still says NULL, or holds this fill's own
        # first wording, so anything typed in Settings stays as it is.
        add_column(db, "businesses", "zra_filled", "INTEGER")
        for b in db.all("SELECT id, name, subtitle, contact, tpin, registered_name, address FROM businesses WHERE zra_filled IS NULL AND LOWER(name) LIKE ?", ("%placid%",)):
            unset = lambda v, *old: (v or "").strip().upper() in ("", "NULL", "NONE") or (v or "").strip() in old
            db.execute(
                "UPDATE businesses SET name=?, subtitle=?, contact=?, tpin=?, registered_name=?, address=?, zra_filled=1 WHERE id=?",
                (
                    "Placid Seedlings" if (b["name"] or "").strip() == "Placid Seedlings Ltd" else b["name"],
                    "" if unset(b["subtitle"]) else b["subtitle"],
                    "Phone: +260977882025, +260971498966" if unset(b["contact"]) else b["contact"],
                    "2989702990" if unset(b["tpin"]) else b["tpin"],
                    "Placid Enterprise Ltd" if unset(b["registered_name"], "Placid Enterprise Limited") else b["registered_name"],
                    "7109/M Mumbwa Road, Lusaka West, Chilanga" if unset(b["address"], "7109/M Mumbwa Road, Lusaka West, Lusaka, Lusaka Province") else b["address"],
                    b["id"],
                ),
            )
        # Placid's two kinds of seedling tray and what a worker is paid for planting one (client's notes, Dec 2026; Mark confirmed the
        # pay is per tray planted): Big, 242 holes, K1.70; Small, 128 holes, K0.85. Added once (trays_filled), and only a kind whose
        # hole count is not set up yet, so a kind already made in HR Settings keeps its own name and pay.
        # Receipt numbers (client, Dec 2026): every payment received toward a sale gets its own number (RCT-00001), made by the app,
        # never typed. receipt_seq is the last number given. Money moved from a pre-payment onto invoices is not new money, so it gets none.
        add_column(db, "cashbook", "receipt_no", "TEXT")
        add_column(db, "businesses", "receipt_seq", "INTEGER")
        add_column(db, "businesses", "receipts_filled", "INTEGER")
        db.execute("CREATE INDEX IF NOT EXISTS cashbook_by_receipt ON cashbook (business_id, receipt_no)")
        # Payments recorded before then are numbered once, oldest first. Only the number is added: no amount changes.
        for b in db.all("SELECT id, receipt_seq FROM businesses WHERE receipts_filled IS NULL"):
            if db.execute("UPDATE businesses SET receipts_filled=1 WHERE id=? AND receipts_filled IS NULL", (b["id"],)).rowcount != 1:
                continue
            rows = db.all(
                f"""SELECT id FROM cashbook WHERE business_id=? AND direction='in' AND amount > 0 AND category IN ('sale', 'customer_payment')
                    AND receipt_no IS NULL AND description NOT LIKE ? ORDER BY occurred_at, id""",
                (b["id"], NO_RECEIPT_PREFIX + "%"),
            )
            start = b["receipt_seq"] or 0
            if rows:
                db.many("UPDATE cashbook SET receipt_no=? WHERE id=?", [(receipt_label(start + n), r["id"]) for n, r in enumerate(rows, 1)])
            db.execute("UPDATE businesses SET receipt_seq=? WHERE id=?", (start + len(rows), b["id"]))
        # Who logged each purchase and when, so a Data entry login can see and take back only what they logged today. An Add to
        # Inventory taken back the same day is marked on its stock adjustment (undone_by), which stays in the log.
        add_column(db, "procurements", "entered_by", "TEXT")
        add_column(db, "procurements", "entered_at", "TEXT")
        add_column(db, "stock_adjustments", "undone_by", "TEXT")
        add_column(db, "stock_adjustments", "undone_at", "TEXT")
        # What one pack of seed weighs, so seeds per gram can be worked out and filled in for the next purchase of the same product
        add_column(db, "products", "pack_grams", "DOUBLE PRECISION")
        add_column(db, "businesses", "trays_filled", "INTEGER")
        for b in db.all("SELECT id FROM businesses WHERE trays_filled IS NULL AND LOWER(name) LIKE ?", ("%placid%",)):
            have = {t["holes"] for t in db.all("SELECT holes FROM tray_types WHERE business_id=? AND active=1", (b["id"],))}
            for name, holes, rate in (("Big tray", 242, 1.70), ("Small tray", 128, 0.85)):
                if holes not in have:
                    db.execute("INSERT INTO tray_types (business_id, name, holes, rate, active, created_at) VALUES (?, ?, ?, ?, 1, ?)",
                               (b["id"], name, holes, rate, time.strftime("%Y-%m-%d %H:%M:%S")))
            db.execute("UPDATE businesses SET trays_filled=1 WHERE id=?", (b["id"],))
        # A cancelled invoice is kept (unlike a deleted one): it stays visible with its original amounts, but its
        # balance owed is zeroed and it is left out of revenue, receivables and reports.
        add_column(db, "invoices", "cancelled_at", "TEXT")
        add_column(db, "invoices", "cancelled_by", "TEXT")
        add_column(db, "invoices", "cancel_reason", "TEXT")
        # Whether a purchase was also added to inventory. Every purchase before this existed went into inventory, so they count as yes.
        add_column(db, "procurements", "in_inventory", "INTEGER DEFAULT 1")
        # The supplier account a purchase belongs to, and the supplier payment a payment-log row came from
        add_column(db, "procurements", "supplier_id", "INTEGER")
        add_column(db, "payment_log", "payment_id", "INTEGER")
        # Each user's own appearance choices: colour theme and how see-through the interface is (0-100)
        add_column(db, "users", "theme", "TEXT")
        add_column(db, "users", "glass", "INTEGER")
        # And their accent colour (NULL = the theme's own) and text size (NULL = normal)
        add_column(db, "users", "accent", "TEXT")
        add_column(db, "users", "text_size", "TEXT")
        # The typeface and how much air the text gets (NULL = Inter, normal)
        add_column(db, "users", "font", "TEXT")
        add_column(db, "users", "text_spacing", "TEXT")
        # Alert settings per business: the WhatsApp number and which alerts are switched on (NULL counts as on)
        # How many seeds one pack holds (seed items only); stock of a seed item is counted in packs
        add_column(db, "products", "seeds_per_pack", "INTEGER")
        # The packaging unit stock is counted in (bag, box, kg, litre...); seed items are always counted in packs
        add_column(db, "products", "unit", "TEXT")
        # Seeds left over from an opened pack after a planting; the next planting uses them first
        add_column(db, "products", "loose_seeds", "INTEGER DEFAULT 0")
        # Whether a planting is really still out there (goes on the POS, can be pre-ordered) or is a historical
        # record only - for example backfilled greenhouse history that no longer physically exists.
        add_column(db, "plantings", "still_in_greenhouse", "INTEGER NOT NULL DEFAULT 1")
        # Set once a business's earlier money records have been copied into the cashbook (see backfill_cashbook in app.py).
        # A business created after Accounts existed starts with it set, since everything it does is recorded as it happens.
        add_column(db, "businesses", "cashbook_ready", "INTEGER")
        # Backups: the hour the end-of-day reminder appears (NULL = the default, -1 = off), and the last backup made
        add_column(db, "businesses", "backup_hour", "INTEGER")
        # The last cashbook entry already recorded when a balance was counted (see balance_counts in app.py)
        add_column(db, "money_balances", "last_id", "INTEGER")
        add_column(db, "businesses", "last_backup_at", "TEXT")
        add_column(db, "businesses", "last_backup_by", "TEXT")
        # Pre-orders: the alert for batches almost ready (NULL counts as on), how many days ahead it comes (NULL = the default),
        # and when each pre-order's reminder was raised, so it is raised once
        add_column(db, "businesses", "alert_preorders", "INTEGER")
        add_column(db, "businesses", "preorder_remind_days", "INTEGER")
        add_column(db, "preorders", "reminded_at", "TEXT")
        add_column(db, "businesses", "alert_phone", "TEXT")
        add_column(db, "businesses", "alert_low_stock", "INTEGER")
        add_column(db, "businesses", "alert_permission", "INTEGER")
        # A demo company: when it ends (local time). At that moment it is deleted with all its records and logins. NULL = a real business.
        add_column(db, "businesses", "demo_expires_at", "TEXT")
        # The day a customer means to collect a pre-order (optional); its reminder comes the day before
        add_column(db, "preorders", "collect_on", "TEXT")
        # A sale collected on a later day: the day (NULL = taken at the time of sale), when it was collected and by whom, and
        # when the reminder the day before was raised. The alert for these can be switched off (NULL counts as on).
        add_column(db, "invoices", "collect_on", "TEXT")
        add_column(db, "invoices", "collected_at", "TEXT")
        add_column(db, "invoices", "collected_by", "TEXT")
        add_column(db, "invoices", "collect_reminded_at", "TEXT")
        add_column(db, "businesses", "alert_collections", "INTEGER")
        # Discounts: the money taken off a sale line (NULL = none). unit_price stays the listed price; line_total is what was charged.
        add_column(db, "invoice_items", "discount", "DOUBLE PRECISION")
        # A sale delivered to the customer on a day: the day (NULL = not a delivery), when it was delivered and by whom, and when the
        # alert that morning was raised. The alert for these can be switched off (NULL counts as on).
        add_column(db, "invoices", "deliver_on", "TEXT")
        add_column(db, "invoices", "delivered_at", "TEXT")
        add_column(db, "invoices", "delivered_by", "TEXT")
        add_column(db, "invoices", "deliver_reminded_at", "TEXT")
        add_column(db, "businesses", "alert_deliveries", "INTEGER")
        # The assistant is off for a business until one of its admins switches it on (it sends records to Google); 1 = on
        add_column(db, "businesses", "assistant_enabled", "INTEGER")
        # The assistant's name, chosen by an admin (no longer used: the wake phrase took its place)
        add_column(db, "businesses", "assistant_name", "TEXT")
        # What an admin set to be said to the listening assistant: the wake phrase asks it something, the stop phrase switches the listening
        # off (NULL = "Hey Assistant" and "Stop listening"). And the voice each person chose for it to speak with (NULL = the default)
        add_column(db, "businesses", "wake_phrase", "TEXT")
        add_column(db, "businesses", "stop_phrase", "TEXT")
        add_column(db, "users", "assistant_voice", "TEXT")
        # A sale made offline keeps the number it had on the device (OFF-...) until it was uploaded and given its invoice number
        add_column(db, "invoices", "offline_ref", "TEXT")
        # The alert to follow up a customer's request (NULL counts as on)
        add_column(db, "businesses", "alert_requests", "INTEGER")
        # How each employee is paid. A casual worker: pay_basis 'trays' and their own rate for a tray (NULL = the business's rate in HR
        # settings). Everyone: a pay schedule (monthly on pay_day, biweekly, weekly, or manual: a date set each time), the next pay date,
        # the last day their payslips cover (paid_through, where the next pay period starts) and the pay date already alerted
        add_column(db, "employees", "pay_basis", "TEXT")
        add_column(db, "employees", "tray_rate", "DOUBLE PRECISION")
        add_column(db, "employees", "pay_schedule", "TEXT")
        add_column(db, "employees", "pay_day", "INTEGER")
        add_column(db, "employees", "next_pay_date", "TEXT")
        add_column(db, "employees", "paid_through", "TEXT")
        add_column(db, "employees", "pay_reminded_for", "TEXT")
        # A payslip's period (first and last day it pays for) and the day it was paid; older payslips have only their pay month
        add_column(db, "payroll", "period_start", "TEXT")
        add_column(db, "payroll", "period_end", "TEXT")
        add_column(db, "payroll", "pay_date", "TEXT")
        # The alert on an employee's pay date (NULL counts as on)
        add_column(db, "businesses", "alert_payroll", "INTEGER")
        # The reminder report to admins: every how many days (NULL = 3, 0 = off), after how many days a ready batch counts as waiting too long
        # (NULL = 30), and the day it was last raised. Each person's last report the assistant has told them about.
        add_column(db, "businesses", "reminder_every", "INTEGER")
        add_column(db, "businesses", "reminder_stale_days", "INTEGER")
        add_column(db, "businesses", "reminder_sent_on", "TEXT")
        add_column(db, "users", "reminders_seen", "TEXT")
        # Restock advice: the days of stock to keep (NULL = 30). The evening brief (NULL counts as on), its WhatsApp copy to the alert
        # number (NULL counts as on), and the day that copy last went, so it goes once a day
        add_column(db, "businesses", "stock_cover_days", "INTEGER")
        add_column(db, "businesses", "evening_brief", "INTEGER")
        add_column(db, "businesses", "brief_whatsapp", "INTEGER")
        add_column(db, "businesses", "brief_sent_on", "TEXT")
        # Each person's own evening brief: switched off (0) or on (NULL), and the day they were last given it
        add_column(db, "users", "evening_brief", "INTEGER")
        add_column(db, "users", "brief_day", "TEXT")
        # Statutory rules became separate employee and employer rates. Settings saved under the old
        # "one rate, paid by one side" rule keep exactly the same effect.
        for column in ("napsa_employee_pct", "napsa_employer_pct", "nhima_employee_pct", "nhima_employer_pct"):
            add_column(db, "hr_settings", column, "DOUBLE PRECISION")
        add_column(db, "hr_settings", "contribution_base", "TEXT")
        # Planting by tray: how many holes a tray usually has (a planting starts from it) and what a casual worker is paid for each tray planted
        add_column(db, "hr_settings", "holes_per_tray", "INTEGER")
        add_column(db, "hr_settings", "tray_rate", "DOUBLE PRECISION")
        add_column(db, "plantings", "trays", "DOUBLE PRECISION")
        add_column(db, "plantings", "holes_per_tray", "INTEGER")
        # Whether an employee plants trays, so they get a tile on Planting Records (set in HR). NULL = not chosen yet: casual workers do.
        add_column(db, "employees", "plants", "INTEGER")
        # What an inventory item is bought for: 'farm' (used on the farm, kept in inventory only), 'sale' (goes on the POS) or 'both'.
        # NULL = never said. And how much of a purchase went straight on the POS for sale (the rest went into inventory for farm use).
        add_column(db, "products", "purpose", "TEXT")
        add_column(db, "procurements", "sale_qty", "INTEGER")
        # What one pack of an item holds, for anything measured out when it is used (a 50 kg bag, a 1 litre bottle): the amount, what it
        # is measured in, and what is left in a pack already opened (used first next time). Seed items keep their own columns for the
        # same thing (seeds_per_pack, loose_seeds). A farm-use line remembers how the opened-pack amount changed, so returning it undoes it.
        add_column(db, "products", "pack_size", "DOUBLE PRECISION")
        add_column(db, "products", "pack_measure", "TEXT")
        add_column(db, "products", "loose_amount", "DOUBLE PRECISION DEFAULT 0")
        add_column(db, "invoice_items", "loose_delta", "DOUBLE PRECISION")
        # The kind of tray a person's trays were (its name is kept with the row), and the pay for one: the kind's rate when the trays
        # were entered, replaced by the rate actually paid once a payslip pays them.
        add_column(db, "planting_trays", "tray_type_id", "INTEGER")
        add_column(db, "planting_trays", "tray_type", "TEXT")
        add_column(db, "planting_trays", "type_rate", "DOUBLE PRECISION")
        # An activity whose product came out of inventory: the farm-use invoice line that took it (several activities share one when a
        # product was logged for everyone on a plot). Removing the last activity on a line puts its stock back.
        add_column(db, "activities", "stock_line_id", "INTEGER")
        # The receipt a purchase was scanned from, if it was
        add_column(db, "procurements", "receipt_id", "INTEGER")
        # A payslip paid by trays keeps how many and at what rate, as it was worked out
        add_column(db, "payroll", "trays", "DOUBLE PRECISION")
        add_column(db, "payroll", "tray_rate", "DOUBLE PRECISION")
        db.execute(
            """UPDATE hr_settings SET
                   napsa_employee_pct = CASE WHEN napsa_bearer = 'employee' THEN napsa_pct ELSE 0 END,
                   napsa_employer_pct = CASE WHEN napsa_bearer = 'employee' THEN 0 ELSE napsa_pct END,
                   nhima_employee_pct = CASE WHEN nhima_bearer = 'employee' THEN nhima_pct ELSE 0 END,
                   nhima_employer_pct = CASE WHEN nhima_bearer = 'employee' THEN 0 ELSE nhima_pct END,
                   contribution_base = 'basic'
               WHERE napsa_employee_pct IS NULL"""
        )
        for statement in INDEXES:
            db.execute(statement)
        db.commit()
    finally:
        db.close()


# --- Start-up work, once per version of the code ---
# Creating the tables, adding columns and repairing older records only has anything to do when the code that does it has
# changed. Every check costs a round trip to the database and ALTER TABLE briefly locks its table, so a cold start skips
# all of it when the database says it already ran for this exact code: the schema, init_schema and the repairs passed in.
def startup_signature(repairs=()):
    parts = list(SCHEMA) + INDEXES
    try:
        parts += [inspect.getsource(init_schema)] + [inspect.getsource(fn) for fn in repairs]
    except (OSError, TypeError):
        return None   # the source cannot be read, so the start-up work always runs
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:20]


def startup_done(signature):
    if signature is None:
        return False
    db = Database()
    try:
        row = db.one("SELECT value FROM app_meta WHERE key='startup'")
        return bool(row) and row["value"] == signature
    except DB_ERRORS:
        db.rollback()   # no app_meta table yet: a new database, or one from before this existed
        return False
    finally:
        db.close()


def mark_startup_done(signature):
    if signature is None:
        return
    db = Database()
    try:
        db.execute("DELETE FROM app_meta WHERE key='startup'")
        db.execute("INSERT INTO app_meta (key, value) VALUES ('startup', ?)", (signature,))
        db.commit()
    except DB_ERRORS:
        db.rollback()
    finally:
        db.close()


# --- Starting the site afresh ---
# No longer called by the app (Dec 20): kept for the tests and in case a wipe is ever wanted again, by a deliberate code change.
# Setting WIPE_ALL_DATA to a new word on the server empties every table once, at the next start, so the first company to set
# up afterwards gets the site to itself (see signup_open in app.py). app_meta remembers the word, so later starts with the same
# word leave the data alone. The ids carry on from where they were, so a browser still holding an old sign-in never lands in
# an account made after the wipe.
def wipe_all_data(word):
    word = (word or "").strip()
    if not word:
        return False
    tables = [re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", s).group(1) for s in SCHEMA if "CREATE TABLE" in s]
    tables = [t for t in tables if t != "app_meta"]
    db = Database()
    try:
        if IS_POSTGRES:
            db.execute("SELECT pg_advisory_xact_lock(733101)")   # two cold starts at once: the second waits, then sees the word
        row = db.one("SELECT value FROM app_meta WHERE key='wiped'")
        if row and row["value"] == word:
            db.rollback()
            return False
        if IS_POSTGRES:
            db.execute("TRUNCATE " + ", ".join(tables))
        else:
            for table in tables:
                db.execute(f"DELETE FROM {table}")
        db.execute("DELETE FROM app_meta WHERE key='wiped'")
        db.execute("INSERT INTO app_meta (key, value) VALUES ('wiped', ?)", (word,))
        db.commit()
        return True
    except DB_ERRORS:
        db.rollback()
        raise
    finally:
        db.close()
