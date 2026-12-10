"""The single entry point for saving transactions, whatever their source.

Plaid sync (sync.py) and the demo generator (generate_demo.py) both pass Plaid-shaped
dicts to these functions, so everything downstream (categories, splits, the MCP server,
the agent) behaves identically on demo data and real bank data.
"""
import merchants
from categories import categorize


def remembered_category(conn, merchant: str) -> str | None:
    row = conn.execute("SELECT category FROM category_rules WHERE merchant = ?", (merchant,)).fetchone()
    return row[0] if row else None


def classify(conn, amount, name, primary, detailed, plaid_merchant,
             transaction_id: str | None = None) -> tuple[str, str, str]:
    """Return (merchant, merchant_method, category). Your decisions beat the rules:
    a per-transaction override first, then a remembered merchant rule, then categories.py."""
    merchant, method = merchants.normalize(name, plaid_merchant)
    override = conn.execute(
        "SELECT category FROM category_overrides WHERE transaction_id = ?", (transaction_id,)
    ).fetchone() if transaction_id else None
    category = override[0] if override else None
    if category is None and amount > 0:
        category = remembered_category(conn, merchant)
    category = category or categorize(amount, name, primary, detailed, plaid_merchant, merchant)
    return merchant, method, category


def upsert_account(conn, item_id: str, institution: str, a: dict) -> None:
    """`a` is a Plaid account object (dict form)."""
    conn.execute(
        """INSERT INTO accounts (account_id, item_id, institution, name, type, subtype, mask)
           VALUES (?,?,?,?,?,?,?)
           ON CONFLICT(account_id) DO UPDATE SET
             institution=excluded.institution, name=excluded.name, type=excluded.type,
             subtype=excluded.subtype, mask=excluded.mask""",
        (a["account_id"], item_id, institution, a.get("name"), str(a.get("type") or ""),
         str(a.get("subtype") or ""), a.get("mask")),
    )


def upsert_transaction(conn, item_id: str, t: dict) -> None:
    """`t` is a Plaid transaction object (dict form)."""
    pfc = t.get("personal_finance_category") or {}
    merchant, method, category = classify(
        conn, t["amount"], t.get("name"), pfc.get("primary"), pfc.get("detailed"), t.get("merchant_name"),
        t["transaction_id"],
    )
    conn.execute(
        """INSERT INTO transactions (transaction_id, item_id, account_id, date, name, merchant_name,
                                     amount, pending, plaid_primary, plaid_detailed, category,
                                     merchant, merchant_method)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(transaction_id) DO UPDATE SET
             date=excluded.date, name=excluded.name, merchant_name=excluded.merchant_name,
             amount=excluded.amount, pending=excluded.pending, plaid_primary=excluded.plaid_primary,
             plaid_detailed=excluded.plaid_detailed, category=excluded.category,
             merchant=excluded.merchant, merchant_method=excluded.merchant_method""",
        (t["transaction_id"], item_id, t["account_id"], str(t["date"]), t.get("name"),
         t.get("merchant_name"), t["amount"], int(t.get("pending", False)),
         pfc.get("primary"), pfc.get("detailed"), category, merchant, method),
    )
    # A pending charge gets a new ID once it posts. Carry your split decision over.
    if t.get("pending_transaction_id"):
        conn.execute(
            "UPDATE OR IGNORE splits SET transaction_id = ? WHERE transaction_id = ?",
            (t["transaction_id"], t["pending_transaction_id"]),
        )


def recategorize(conn) -> None:
    """Re-apply merchant matching and category rules to every stored transaction."""
    rows = conn.execute(
        "SELECT transaction_id, amount, name, merchant_name, plaid_primary, plaid_detailed FROM transactions"
    ).fetchall()
    updates = []
    for r in rows:
        merchant, method, category = classify(
            conn, r["amount"], r["name"], r["plaid_primary"], r["plaid_detailed"], r["merchant_name"],
            r["transaction_id"],
        )
        updates.append((merchant, method, category, r["transaction_id"]))
    conn.executemany(
        "UPDATE transactions SET merchant = ?, merchant_method = ?, category = ? WHERE transaction_id = ?",
        updates,
    )
    conn.commit()
