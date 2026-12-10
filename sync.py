"""Pull new/changed/removed transactions for every connected bank. Safe to run daily."""
import json
import time

import plaid
from plaid.model.transactions_sync_request import TransactionsSyncRequest

import db
from ingest import recategorize, upsert_account, upsert_transaction
from plaid_client import get_client
from splits import find_candidates


def fetch_changes(client, access_token: str, cursor: str | None):
    """Page through /transactions/sync. Restarts if the data changes mid-pagination."""
    while True:
        added, modified, removed, accounts, next_cursor = [], [], [], [], cursor
        try:
            while True:
                kwargs = {"access_token": access_token}
                if next_cursor:
                    kwargs["cursor"] = next_cursor
                page = client.transactions_sync(TransactionsSyncRequest(**kwargs)).to_dict()
                added += page["added"]
                modified += page["modified"]
                removed += page["removed"]
                accounts = page.get("accounts") or accounts
                next_cursor = page["next_cursor"]
                if not page["has_more"]:
                    return added, modified, removed, accounts, next_cursor
        except plaid.ApiException as e:
            if json.loads(e.body).get("error_code") == "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION":
                continue
            raise


def sync_item(client, conn, item) -> int:
    added, modified, removed, accounts, cursor = fetch_changes(client, item["access_token"], item["cursor"])

    # A brand-new item may not have its first batch ready yet. Wait briefly.
    tries = 0
    while item["cursor"] is None and not added and tries < 10:
        time.sleep(3)
        tries += 1
        added, modified, removed, accounts, cursor = fetch_changes(client, item["access_token"], None)

    for a in accounts:
        upsert_account(conn, item["item_id"], item["institution"], a)
    for t in added + modified:
        upsert_transaction(conn, item["item_id"], t)
    for r in removed:
        conn.execute("DELETE FROM transactions WHERE transaction_id = ?", (r["transaction_id"],))
    conn.execute("UPDATE items SET cursor = ? WHERE item_id = ?", (cursor, item["item_id"]))
    conn.commit()  # transactions and cursor saved together, so a crash never skips data
    print(f"{item['institution']}: +{len(added)} added, ~{len(modified)} modified, -{len(removed)} removed")
    return len(added)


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
