"""Create a fake Sandbox bank connection (no login page needed) and save it.

    python link_sandbox.py           # connect a fake bank
    python link_sandbox.py --demo    # also add a group dinner + friends' Zelle paybacks
    python link_sandbox.py --add-demo  # add the demo dinner to the bank already connected
"""
import sys
import time
from datetime import date, timedelta

from plaid.model.custom_sandbox_transaction import CustomSandboxTransaction
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.products import Products
from plaid.model.sandbox_public_token_create_request import SandboxPublicTokenCreateRequest
from plaid.model.sandbox_public_token_create_request_options import SandboxPublicTokenCreateRequestOptions
from plaid.model.sandbox_transactions_create_request import SandboxTransactionsCreateRequest
from plaid.model.transactions_refresh_request import TransactionsRefreshRequest

import db
from plaid_client import get_client

INSTITUTION_ID = "ins_109508"  # "First Platypus Bank", a Plaid test bank


def add_demo_transactions(client, access_token: str) -> None:
    today = date.today()

    def txn(days_ago, amount, description):
        d = today - timedelta(days=days_ago)
        return CustomSandboxTransaction(
            date_transacted=d, date_posted=d, amount=amount, description=description, iso_currency_code="USD"
        )

    client.sandbox_transactions_create(SandboxTransactionsCreateRequest(
        access_token=access_token,
        transactions=[
            txn(9, 14.50, "Chipotle"),
            txn(7, 18.25, "Joe's Pizza"),
            txn(5, 12.00, "Blue Bottle Coffee"),
            txn(3, 168.00, "Carbone Restaurant"),        # dinner for 4, paid on your card
            txn(2, -42.00, "Zelle payment from Amy L"),  # friends paying you back
            txn(2, -42.00, "Zelle payment from Ben K"),
            txn(1, -42.00, "Zelle payment from Chris W"),
        ],
    ))
    # Custom sandbox transactions only show up after Plaid re-checks the "bank".
    client.transactions_refresh(TransactionsRefreshRequest(access_token=access_token))
    print("Added demo transactions: a $168 group dinner and three $42 Zelle paybacks.")


def main() -> None:
    client = get_client()
    if "--add-demo" in sys.argv:  # add the demo dinner to the bank you already connected
        item = db.connect().execute("SELECT access_token FROM items LIMIT 1").fetchone()
        if not item:
            raise SystemExit("No bank connected yet. Run: python link_sandbox.py --demo")
        add_demo_transactions(client, item["access_token"])
        print("Next: python sync.py")
        return
    resp = client.sandbox_public_token_create(SandboxPublicTokenCreateRequest(
        institution_id=INSTITUTION_ID,
        initial_products=[Products("transactions")],
        # This test user has realistic transactions and accepts custom ones.
        options=SandboxPublicTokenCreateRequestOptions(
            override_username="user_transactions_dynamic", override_password="any"
        ),
    ))
    exchange = client.item_public_token_exchange(ItemPublicTokenExchangeRequest(public_token=resp.public_token))

    conn = db.connect()
    conn.execute(
        "INSERT INTO items (item_id, access_token, institution) VALUES (?, ?, ?)",
        (exchange.item_id, exchange.access_token, "First Platypus Bank (sandbox)"),
    )
    conn.commit()
    print(f"Connected sandbox item {exchange.item_id}")

    if "--demo" in sys.argv:
        time.sleep(2)  # give Plaid a moment to finish setting up the item
        add_demo_transactions(client, exchange.access_token)

    print("Next: python sync.py")


if __name__ == "__main__":
    main()
