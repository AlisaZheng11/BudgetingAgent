"""Pull new/changed/removed transactions for every connected bank. Safe to run daily."""
import json
import time

import plaid
from plaid.model.transactions_sync_request import TransactionsSyncRequest

import db
from categories import categorize
from plaid_client import get_client
from splits import find_candidates


def fetch_changes(client, access_token: str, cursor: str | None):
    """Page through /transactions/sync. Restarts if the data changes mid-pagination."""
    while True:
        added, modified, removed, next_cursor = [], [], [], cursor
        try:
            while True:
                kwargs = {"access_token": access_token}
                if next_cursor:
                    kwargs["cursor"] = next_cursor
                page = client.transactions_sync(TransactionsSyncRequest(**kwargs)).to_dict()
                added += page["added"]
                modified += page["modified"]
                removed += page["removed"]
                next_cursor = page["next_cursor"]
                if not page["has_more"]:
                    return added, modified, removed, next_cursor
        except plaid.ApiException as e:
            if json.loads(e.body).get("error_code") == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                continue
            raise


def upsert(conn, item_id: str, t: dict) -> None:
    pfc = t.get("personal_finance_category") or {}
    category = categorize(t["amount"], t.get("name"), pfc.get("primary"), pfc.get("detailed"), t.get("merchant_name"))
    conn.execute(
        """INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(transaction_id) DO UPDATE SET
             date=excluded.date, name=excluded.name, merchant_name=excluded.merchant_name,
             amount=excluded.amount, pending=excluded.pending, plaid_primary=excluded.plaid_primary,
             plaid_detailed=excluded.plaid_detailed, category=excluded.category""",
        (t["transaction_id"], item_id, t["account_id"], str(t["date"]), t.get("name"),
         t.get("merchant_name"), t["amount"], int(t.get("pending", False)),
         pfc.get("primary"), pfc.get("detailed"), category),
    )
    # A pending charge gets a new ID once it posts. Carry your split decision over.
    if t.get("pending_transaction_id"):
        conn.execute(
            "UPDATE OR IGNORE splits SET transaction_id = ? WHERE transaction_id = ?",
            (t["transaction_id"], t["pending_transaction_id"]),
        )


def sync_item(client, conn, item) -> int:
    added, modified, removed, cursor = fetch_changes(client, item["access_token"], item["cursor"])

    # A brand-new item may not have its first batch ready yet. Wait briefly.
    tries = 0
    while item["cursor"] is None and not added and tries < 10:
        time.sleep(3)
        tries += 1
        added, modified, removed, cursor = fetch_changes(client, item["access_token"], None)

    for t in added + modified:
        upsert(conn, item["item_id"], t)
    for r in removed:
        conn.execute("DELETE FROM transactions WHERE transaction_id = ?", (r["transaction_id"],))
    conn.execute("UPDATE items SET cursor = ? WHERE item_id = ?", (cursor, item["item_id"]))
    conn.commit()  # transactions and cursor saved together, so a crash never skips data
    print(f"{item['institution']}: +{len(added)} added, ~{len(modified)} modified, -{len(removed)} removed")
    return len(added)


def recategorize(conn) -> None:
    """Re-apply categories.py to every stored transaction, so rule edits take effect."""
    rows = conn.execute(
        "SELECT transaction_id, amount, name, merchant_name, plaid_primary, plaid_detailed FROM transactions"
    )
    conn.executemany(
        "UPDATE transactions SET category = ? WHERE transaction_id = ?",
        [(categorize(r["amount"], r["name"], r["plaid_primary"], r["plaid_detailed"], r["merchant_name"]),
          r["transaction_id"])
         for r in rows.fetchall()],
    )
    conn.commit()


def main() -> None:
    client = get_client()
    conn = db.connect()
    items = conn.execute("SELECT * FROM items").fetchall()
    if not items:
        raise SystemExit("No banks connected yet. Run: python link_sandbox.py")
    for item in items:
        sync_item(client, conn, item)
    recategorize(conn)

    pending_review = find_candidates(conn)
    if pending_review:
        print(f"\n{len(pending_review)} unusually large charge(s) may have been shared. Run: python splits.py")


if __name__ == "__main__":
    main()
