"""SQLite storage. One local file: budget.db (your data) or demo.db (generated demo data).
Set BUDGET_DB to choose which file to use. Both are git-ignored."""
import os
import sqlite3
from datetime import date
from pathlib import Path

DB_PATH = Path(os.getenv("BUDGET_DB", Path(__file__).parent / "budget.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    item_id      TEXT PRIMARY KEY,
    access_token TEXT NOT NULL,
    institution  TEXT,
    cursor       TEXT              -- /transactions/sync position; NULL = never synced
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id  TEXT PRIMARY KEY,
    item_id     TEXT,
    institution TEXT,
    name        TEXT,              -- e.g. "Everyday Checking"
    type        TEXT,              -- depository | credit | investment | loan
    subtype     TEXT,              -- checking | credit card | ...
    mask        TEXT               -- last 4 digits
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    item_id        TEXT,
    account_id     TEXT,
    date           TEXT NOT NULL,  -- YYYY-MM-DD
    name           TEXT,           -- raw bank description, e.g. "SQ *BLUEBTL 0423 NY"
    merchant_name  TEXT,           -- Plaid's merchant name, often missing
    amount         REAL NOT NULL,  -- Plaid convention: positive = money out
    pending        INTEGER NOT NULL DEFAULT 0,
    plaid_primary  TEXT,
    plaid_detailed TEXT,
    category       TEXT NOT NULL   -- your category (see categories.py)
);

-- Adjustable monthly budgets: edit with `python budget.py set "Eating out" 250`
CREATE TABLE IF NOT EXISTS budgets (
    category      TEXT PRIMARY KEY,
    monthly_limit REAL NOT NULL
);

-- Your decision on a shared bill. people = 1 means "reviewed, it was all mine"; 0 = custom share.
CREATE TABLE IF NOT EXISTS splits (
    transaction_id TEXT PRIMARY KEY,
    people         INTEGER NOT NULL,
    my_share       REAL NOT NULL,
    decided_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Categories you confirmed once and asked to remember, e.g. Zelle to your roommate = Rent.
CREATE TABLE IF NOT EXISTS category_rules (
    merchant   TEXT PRIMARY KEY,   -- clean merchant / counterparty name
    category   TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- A category you set for one specific transaction (without making it a rule).
CREATE TABLE IF NOT EXISTS category_overrides (
    transaction_id TEXT PRIMARY KEY,
    category       TEXT NOT NULL,
    note           TEXT,
    created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

# Columns added after the first version; added to older databases on connect.
MIGRATIONS = {
    "transactions": {"merchant": "TEXT", "merchant_method": "TEXT"},
}

# What reports and the agent read. my_amount = your share after splits.
SPENDING_VIEW = """
DROP VIEW IF EXISTS spending;
CREATE VIEW spending AS
SELECT t.transaction_id, t.date, t.name AS description, t.merchant, t.category,
       t.amount, COALESCE(s.my_share, t.amount) AS my_amount, s.people AS split_people,
       t.pending, a.name AS account_name, a.institution, a.type AS account_type
FROM transactions t
LEFT JOIN splits s USING (transaction_id)
LEFT JOIN accounts a USING (account_id);
"""

DEFAULT_BUDGETS = {
    "Groceries": 300,
    "Eating out": 200,
    "Takeout": 100,
    "Entertainment": 100,
    "Transport": 80,
    "Shopping": 150,
}

DEFAULT_SETTINGS = {
    # A charge is flagged for split review if it is at least split_min_amount
    # AND more than split_median_multiple x your typical (median) charge there.
    "split_min_amount": "40",
    "split_median_multiple": "2.5",
    "split_categories": "Eating out, Takeout",  # comma-separated
}


def connect(path: Path | str | None = None, read_only: bool = False) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    if read_only:
        # Enforced by SQLite itself: any write raises "attempt to write a readonly database".
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        return conn
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for table, columns in MIGRATIONS.items():
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, col_type in columns.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_type}")
    conn.executescript(SPENDING_VIEW)
    if conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0] == 0:
        conn.executemany("INSERT INTO budgets VALUES (?, ?)", DEFAULT_BUDGETS.items())
    conn.executemany("INSERT OR IGNORE INTO settings VALUES (?, ?)", DEFAULT_SETTINGS.items())
    conn.commit()
    return conn


def get_setting(conn, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def today(conn) -> date:
    """The real date, unless the database pins one. The demo pins it so answers never change."""
    pinned = get_setting(conn, "today")
    return date.fromisoformat(pinned) if pinned else date.today()
