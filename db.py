"""SQLite storage. Everything lives in one local file (budget.db, git-ignored)."""
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.getenv("BUDGET_DB", Path(__file__).parent / "budget.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    item_id      TEXT PRIMARY KEY,
    access_token TEXT NOT NULL,
    institution  TEXT,
    cursor       TEXT              -- /transactions/sync position; NULL = never synced
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    item_id        TEXT,
    account_id     TEXT,
    date           TEXT NOT NULL,  -- YYYY-MM-DD
    name           TEXT,
    merchant_name  TEXT,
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

-- Your decision on a shared bill. people = 1 means "reviewed, it was all mine".
CREATE TABLE IF NOT EXISTS splits (
    transaction_id TEXT PRIMARY KEY,
    people         INTEGER NOT NULL,
    my_share       REAL NOT NULL,
    decided_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- What every report should read: my_amount is your share after splits.
CREATE VIEW IF NOT EXISTS spending AS
SELECT t.*, COALESCE(s.my_share, t.amount) AS my_amount, s.people
FROM transactions t LEFT JOIN splits s USING (transaction_id);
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


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM budgets").fetchone()[0] == 0:
        conn.executemany("INSERT INTO budgets VALUES (?, ?)", DEFAULT_BUDGETS.items())
    conn.executemany("INSERT OR IGNORE INTO settings VALUES (?, ?)", DEFAULT_SETTINGS.items())
    conn.commit()
    return conn


def get_setting(conn, key: str) -> str:
    return conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()[0]
