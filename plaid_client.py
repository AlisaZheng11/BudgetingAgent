import os

import plaid
from dotenv import load_dotenv
from plaid.api import plaid_api

load_dotenv()

ENVIRONMENTS = {"sandbox": plaid.Environment.Sandbox, "production": plaid.Environment.Production}


def get_client() -> plaid_api.PlaidApi:
    env = os.getenv("PLAID_ENV", "sandbox").lower()
    client_id, secret = os.getenv("PLAID_CLIENT_ID"), os.getenv("PLAID_SECRET")
    if not client_id or not secret:
        raise SystemExit("Missing PLAID_CLIENT_ID or PLAID_SECRET. Copy .env.example to .env and fill it in.")
    if env not in ENVIRONMENTS:
        raise SystemExit(f"PLAID_ENV must be one of {list(ENVIRONMENTS)}, got {env!r}")
    config = plaid.Configuration(host=ENVIRONMENTS[env], api_key={"clientId": client_id, "secret": secret})
    return plaid_api.PlaidApi(plaid.ApiClient(config))
