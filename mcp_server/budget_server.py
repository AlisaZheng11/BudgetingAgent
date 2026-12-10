"""Budget MCP server: the agent's only way to see or change budget data.

Run standalone (stdio):  python mcp_server/budget_server.py
The agent starts it as a subprocess and talks MCP over stdin/stdout.

Tools marked readOnlyHint=True only read. The others change data, and the agent loop
requires human approval before calling them (it reads these hints from the server).
No tool can move money: bank access is read-only by design.
"""
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # import project modules

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

import db
import ingest
import merchants
from budget import month_summary
from categories import ALL_CATEGORIES, NEEDS_REVIEW, NON_SPENDING
from splits import find_candidates, nearby_paybacks

MAX_ROWS = 200
QUERY_TIMEOUT_SECONDS = 3
HIDDEN_TABLES = {"items", "settings"}  # items holds bank access tokens: never readable via SQL

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
WRITES = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False)

mcp = FastMCP(
    "budget",
    instructions=(
        "Personal budget data: transactions, budgets, split bills and categories. "
        "Amounts: positive = money spent, negative = money received. "
        "Always use the `spending` view and its my_amount column for 'how much did I spend' "
        "questions: it is the user's share after split bills."
    ),
)

SCHEMA_GUIDE = """
spending (view) - one row per transaction. USE THIS for spending questions.
  transaction_id TEXT, date TEXT 'YYYY-MM-DD', description TEXT (raw bank text),
  merchant TEXT (clean name, e.g. 'Blue Bottle Coffee'), category TEXT,
  amount REAL (full charge; positive = money out, negative = money in),
  my_amount REAL (the user's share after splits; use this for spending totals),
  split_people INTEGER (NULL = not split), pending INTEGER (1 = not posted yet),
  account_name TEXT, institution TEXT, account_type TEXT ('credit' | 'depository')
budgets (category TEXT, monthly_limit REAL)
splits (transaction_id TEXT, people INTEGER, my_share REAL, decided_at TEXT)
category_rules (merchant TEXT, category TEXT) - categories the user asked to remember
Notes: "spending" means amount > 0 AND category NOT IN ({non_spending}).
Dates are text; use strftime('%Y-%m', date) for months. SQLite dialect.
""".strip()


def _rw():
    return db.connect()


def _authorizer(action, arg1, arg2, dbname, source):
    """Database-level permission: deny any read of hidden tables, whatever the SQL says."""
    if action == sqlite3.SQLITE_READ and arg1 in HIDDEN_TABLES:
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


@mcp.tool(annotations=READ_ONLY)
def describe_data() -> dict:
    """Describe the data: table schema for SQL, categories, accounts, date range, the
    current date, budgets and known merchant names. Call this before writing SQL."""
    conn = _rw()
    first, last = conn.execute("SELECT MIN(date), MAX(date) FROM transactions").fetchone()
    return {
        "schema": SCHEMA_GUIDE.format(non_spending=", ".join(f"'{c}'" for c in sorted(NON_SPENDING))),
        "today": db.today(conn).isoformat(),
        "date_range": [first, last],
        "categories": ALL_CATEGORIES,
        "non_spending_categories": sorted(NON_SPENDING),
        "budgets": dict(conn.execute("SELECT category, monthly_limit FROM budgets").fetchall()),
        "accounts": [dict(r) for r in conn.execute("SELECT institution, name, type, mask FROM accounts")],
        "merchants": [r[0] for r in conn.execute(
            "SELECT merchant FROM transactions GROUP BY merchant ORDER BY COUNT(*) DESC")],
    }


@mcp.tool(annotations=READ_ONLY)
def run_query(sql: str) -> dict:
    """Run ONE read-only SQL SELECT against the budget database (SQLite) and return rows.
    Use for any question about spending. Prefer the `spending` view and my_amount.
    Writes are impossible: the database is opened read-only."""
    statement = sql.strip().rstrip(";")
    if not statement.lower().startswith(("select", "with")):
        return {"error": "Only SELECT queries are allowed."}
    conn = db.connect(read_only=True)
    conn.set_authorizer(_authorizer)
    deadline = time.monotonic() + QUERY_TIMEOUT_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = conn.execute(statement)
        rows = cur.fetchmany(MAX_ROWS + 1)
    except sqlite3.Error as e:  # includes "not authorized", read-only and timeout errors
        return {"error": f"{type(e).__name__}: {e}"}
    columns = [d[0] for d in cur.description]
    result = {
        "columns": columns,
        "rows": [list(r) for r in rows[:MAX_ROWS]],
        "truncated": len(rows) > MAX_ROWS,
    }
    # Self-correction hint: empty results are the most common silent Text2SQL failure
    # (a merchant/category spelled differently from the stored value). Say so explicitly.
    if not rows or all(v is None for v in rows[0]) and len(rows) == 1:
        result["note"] = ("No matching rows. Before answering $0 or 'none', check spellings: use "
                          "find_merchant for merchant names and describe_data for exact category names.")
    return result


@mcp.tool(annotations=READ_ONLY)
def find_merchant(name: str) -> dict:
    """Match a merchant name as the user typed it ('blue bottle', 'bluebottle', 'trader joes')
    to the exact merchant names stored in the data. Use before filtering SQL by merchant."""
    conn = _rw()
    known = [r[0] for r in conn.execute("SELECT DISTINCT merchant FROM transactions WHERE merchant IS NOT NULL")]
    matches = merchants.match_query(name, known)
    return {"query": name, "matches": [{"merchant": m, "score": s} for m, s in matches]}


@mcp.tool(annotations=READ_ONLY)
def get_budget_status(month: str | None = None) -> dict:
    """Spending vs. budget per category for a month ('YYYY-MM'; default: the current month),
    using the user's share after splits."""
    conn = _rw()
    return month_summary(conn, month or db.today(conn).strftime("%Y-%m"))


@mcp.tool(annotations=READ_ONLY)
def get_review_queue() -> dict:
    """Items that need the user's decision: (1) unusually large charges that look shared,
    with payments friends sent afterwards; (2) transactions in the 'Uncategorized' category,
    with how the same merchant was categorized before (if ever)."""
    conn = _rw()
    shared = []
    for t in find_candidates(conn):
        paybacks = nearby_paybacks(conn, t)
        shared.append({
            "transaction_id": t["transaction_id"], "date": t["date"], "merchant": t["merchant"],
            "amount": t["amount"], "account_id": t["account_id"],
            "paybacks_within_7_days": [
                {"date": p["date"], "from": p["merchant"], "amount": -p["amount"]} for p in paybacks
            ],
            "suggested_people": len(paybacks) + 1 if paybacks else None,
        })
    uncategorized = []
    for t in conn.execute(
        "SELECT * FROM spending WHERE category = ? AND amount > 0 ORDER BY date", (NEEDS_REVIEW,)
    ):
        history = conn.execute(
            """SELECT o.category, o.note FROM category_overrides o JOIN transactions x USING (transaction_id)
               WHERE x.merchant = ? AND x.transaction_id != ?""",
            (t["merchant"], t["transaction_id"]),
        ).fetchall()
        uncategorized.append({
            "transaction_id": t["transaction_id"], "date": t["date"], "description": t["description"],
            "merchant": t["merchant"], "amount": t["amount"],
            "previous_decisions_for_this_merchant": [dict(h) for h in history],
        })
    return {"possible_shared_bills": shared, "uncategorized": uncategorized}


@mcp.tool(annotations=WRITES)
def record_split(transaction_id: str, people: int | None = None, my_share: float | None = None) -> dict:
    """Record the user's share of a shared bill. Give EITHER people (an even split, 1 = it was
    all theirs) OR my_share (an exact dollar amount). Requires the user's approval."""
    conn = _rw()
    t = conn.execute("SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)).fetchone()
    if not t:
        return {"error": f"No transaction {transaction_id}"}
    if (people is None) == (my_share is None):
        return {"error": "Give exactly one of people or my_share."}
    if people is not None:
        if people < 1:
            return {"error": "people must be at least 1"}
        share = round(t["amount"] / people, 2)
    else:
        if not 0 <= my_share <= t["amount"]:
            return {"error": f"my_share must be between 0 and {t['amount']}"}
        share, people = round(my_share, 2), 0
    conn.execute("INSERT OR REPLACE INTO splits (transaction_id, people, my_share) VALUES (?, ?, ?)",
                 (transaction_id, people, share))
    conn.commit()
    return {"ok": True, "merchant": t["merchant"], "amount": t["amount"], "my_share": share,
            "people": people or None}


@mcp.tool(annotations=WRITES)
def set_category(transaction_id: str, category: str, remember_for_merchant: bool = False,
                 note: str | None = None) -> dict:
    """Set a transaction's category. With remember_for_merchant=True, also apply it to every
    past and future transaction from the same merchant/person. Requires the user's approval."""
    if category not in ALL_CATEGORIES:
        return {"error": f"Unknown category. Choose one of: {', '.join(ALL_CATEGORIES)}"}
    conn = _rw()
    t = conn.execute("SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)).fetchone()
    if not t:
        return {"error": f"No transaction {transaction_id}"}
    conn.execute(
        "INSERT OR REPLACE INTO category_overrides (transaction_id, category, note) VALUES (?, ?, ?)",
        (transaction_id, category, note),
    )
    if remember_for_merchant:
        conn.execute("INSERT OR REPLACE INTO category_rules (merchant, category) VALUES (?, ?)",
                     (t["merchant"], category))
    conn.commit()
    ingest.recategorize(conn)
    changed = conn.execute("SELECT COUNT(*) FROM transactions WHERE merchant = ? AND category = ?",
                           (t["merchant"], category)).fetchone()[0] if remember_for_merchant else 1
    return {"ok": True, "merchant": t["merchant"], "category": category,
            "remembered_for_merchant": remember_for_merchant, "transactions_now_in_category": changed}


if __name__ == "__main__":
    mcp.run()  # stdio
