"""Build demo.db: a fictional NYC grad student's finances, Sept 1 - Dec 8, 2026.

    python generate_demo.py            # writes demo.db (overwrites it)
    python generate_demo.py out.db     # or another path

Deterministic: a fixed random seed and a pinned "today" (2026-12-09), so every run
produces identical data and the README's expected answers never change.

Transactions are Plaid-shaped dicts saved through ingest.py, the same path real Plaid
data takes, so everything downstream is exercised exactly as it would be in production.
"""
import hashlib
import random
import sys
from datetime import date, timedelta
from pathlib import Path

import db
import ingest

SEED = 2026
START, END = date(2026, 9, 1), date(2026, 12, 8)
DEMO_TODAY = "2026-12-09"

BANKS = {
    "demo-northstar": "Northstar Bank",
    "demo-hudson": "Hudson Credit Union",
}
ACCOUNTS = [  # Plaid account objects. Card at one bank, checking at another (like most people).
    ("demo-northstar", {"account_id": "acct_card", "name": "Northstar Rewards Card",
                        "type": "credit", "subtype": "credit card", "mask": "4417"}),
    ("demo-hudson", {"account_id": "acct_checking", "name": "Everyday Checking",
                     "type": "depository", "subtype": "checking", "mask": "0921"}),
]
CARD, CHECKING = "acct_card", "acct_checking"
ITEM_OF = {CARD: "demo-northstar", CHECKING: "demo-hudson"}

DEMO_BUDGETS = {
    "Groceries": 300, "Eating out": 200, "Takeout": 100, "Entertainment": 60,
    "Transport": 60, "Shopping": 120, "Health": 50, "Rent": 1750,
}

# (raw description, Plaid merchant_name or None, Plaid primary, Plaid detailed, low, high)
GROCERIES = [
    ("TRADER JOE S #543 QPS", "Trader Joe's", "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", 38, 72),
    ("WHOLEFDS MKT 10234", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", 25, 60),
    ("KEY FOOD 1127 NEW YORK", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_GROCERIES", 12, 30),
]
COFFEE = [  # the same two shops, spelled the way different card terminals spell them
    ("SQ *BLUEBTL 0423 NY", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", 4.75, 7.50),
    ("BLUE BOTTLE COFFEE #12", "Blue Bottle Coffee", "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", 4.75, 7.50),
    ("TST* BLUE BOTTLE - BRYANT PK", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", 4.75, 7.50),
    ("STARBUCKS STORE 08812", "Starbucks", "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", 4.25, 6.95),
    ("SBUX 08812 NEW YORK", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", 4.25, 6.95),
    ("BLU BOTTLE COFFE NY", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_COFFEE", 4.75, 7.50),  # typo: fuzzy match
]
LUNCH = [
    ("CHIPOTLE 2291", "Chipotle", "FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD", 12.5, 16),
    ("CHIPOTL 2291 NEW YORK", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD", 12.5, 16),  # typo
    ("SWEETGREEN COLUMBUS", "Sweetgreen", "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT", 14.5, 18),
    ("TST* JOES PIZZA BROADWAY", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT", 7, 12),
    ("SHAKESHACK #12 NYC", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD", 14, 20),
]
TAKEOUT = [  # Plaid files these as restaurants; our rules move them to Takeout
    ("DOORDASH*THAI VILLA", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT", 26, 38),
    ("UBER *EATS PENDING", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT", 22, 34),
    ("GRUBHUB*JOESPIZZA", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_FAST_FOOD", 24, 32),
    ("SEAMLSS*CAFE HABANA", None, "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT", 25, 36),
]
SHOPPING = [
    ("AMZN Mktp US*2K4L71XQ2", None, "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_ONLINE_MARKETPLACES", 12, 48),
    ("TARGET 00012345", "Target", "GENERAL_MERCHANDISE", "GENERAL_MERCHANDISE_SUPERSTORES", 20, 55),
]


class Ledger:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.rows: list[dict] = []

    def add(self, day: date, account: str, amount: float, name: str, primary: str, detailed: str,
            merchant_name: str | None = None) -> dict:
        tid = "txn_" + hashlib.sha1(f"{day}|{account}|{name}|{amount}|{len(self.rows)}".encode()).hexdigest()[:16]
        row = {
            "transaction_id": tid, "account_id": account, "date": day.isoformat(), "name": name,
            "merchant_name": merchant_name, "amount": round(amount, 2),
            "pending": day >= END,  # the most recent day hasn't posted yet, like a real bank feed
            "personal_finance_category": {"primary": primary, "detailed": detailed},
        }
        self.rows.append(row)
        return row

    def pick(self, options, day, account=CARD):
        name, merchant, primary, detailed, low, high = self.rng.choice(options)
        return self.add(day, account, self.rng.uniform(low, high), name, primary, detailed, merchant)


def build() -> tuple[Ledger, dict]:
    led = Ledger()
    scenes = {}
    day = START
    while day <= END:
        dom, wd = day.day, day.weekday()

        # --- Monthly, on fixed days ---
        if dom in (1, 15):
            led.add(day, CHECKING, -1650.00, "UNIVERSITY STIPEND PPD ID 8812", "INCOME", "INCOME_WAGES")
        if dom == 1:  # rent goes to the roommate by Zelle; a remembered rule files it as Rent
            led.add(day, CHECKING, 1750.00, f"Zelle payment to Maya R Conf# {led.rng.randint(10**7, 10**8)}",
                    "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")
        if dom == 3:
            led.add(day, CARD, 11.99, "SPOTIFY USA", "ENTERTAINMENT", "ENTERTAINMENT_MUSIC_AND_AUDIO", "Spotify")
        if dom == 7:
            led.add(day, CARD, 15.49, "NETFLIX.COM", "ENTERTAINMENT", "ENTERTAINMENT_TV_AND_MOVIES", "Netflix")
        if dom == 12:
            led.add(day, CARD, 2.99, "APPLE.COM/BILL", "GENERAL_SERVICES", "GENERAL_SERVICES_OTHER_GENERAL_SERVICES")
        if dom == 16:
            led.add(day, CHECKING, 200.00, "ROBINHOOD DES:FUNDS ID:5521", "TRANSFER_OUT",
                    "TRANSFER_OUT_INVESTMENT_AND_RETIREMENT_FUNDS")
        if dom == 22:  # paying the card from checking: both halves must be excluded from spending
            prev = [r["amount"] for r in led.rows if r["account_id"] == CARD and r["amount"] > 0
                    and (day - date.fromisoformat(r["date"])).days <= 31]
            paid = round(sum(prev), 2) or 912.40
            led.add(day, CHECKING, paid, "NORTHSTAR CARD AUTOPAY PPD", "LOAN_PAYMENTS",
                    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")
            led.add(day, CARD, -paid, "AUTOPAY PAYMENT - THANK YOU", "LOAN_PAYMENTS",
                    "LOAN_PAYMENTS_CREDIT_CARD_PAYMENT")

        # --- Weekly rhythm ---
        if wd == 5:  # Saturday groceries
            led.pick(GROCERIES, day)
        if wd in (0, 3):  # subway twice a week
            led.add(day, CARD, 2.90, "MTA*NYCT PAYGO", "TRANSPORTATION", "TRANSPORTATION_PUBLIC_TRANSIT")
        if wd in (1, 4):
            led.pick(COFFEE, day)
        if wd in (2, 4) and led.rng.random() < 0.7:
            led.pick(LUNCH, day)
        if wd == 6:  # Sunday-night takeout
            led.pick(TAKEOUT, day)

        # --- Monthly-ish extras ---
        if dom in (9, 24):
            led.pick(SHOPPING, day)
        if dom == 18:
            led.add(day, CARD, led.rng.uniform(9, 24), "CVS/PHARMACY #02118", "MEDICAL",
                    "MEDICAL_PHARMACIES_AND_SUPPLEMENTS")
        if dom == 26:
            led.add(day, CARD, 17.99, "AMC 34TH ST 14", "ENTERTAINMENT", "ENTERTAINMENT_TV_AND_MOVIES")
        if dom == 11:
            led.add(day, CARD, led.rng.uniform(14, 26), "UBER *TRIP HELP.UBER.COM", "TRANSPORTATION",
                    "TRANSPORTATION_TAXIS_AND_RIDE_SHARES")
        day += timedelta(days=1)

    # --- Scenes: one story per concept ---
    def group_dinner(key, d, name, total, friends):
        bill = led.add(d, CARD, total, name, "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT")
        share = round(total / (len(friends) + 1), 2)
        for i, friend in enumerate(friends):  # paybacks land at the OTHER bank, 1-2 days later
            led.add(d + timedelta(days=1 + i // 2), CHECKING, -share, f"Zelle payment from {friend}",
                    "TRANSFER_IN", "TRANSFER_IN_ACCOUNT_TRANSFER")
        scenes[key] = bill

    group_dinner("lilia", date(2026, 9, 19), "TST* LILIA BROOKLYN", 192.00, ["Amy L", "Ben K", "Chris W"])
    group_dinner("buddakan", date(2026, 10, 24), "BUDDAKAN NY", 210.00, ["Amy L", "Dana P", "Ben K", "Chris W"])
    group_dinner("carbone", date(2026, 12, 5), "CARBONE NEW YORK", 168.00, ["Amy L", "Ben K", "Chris W"])

    # A friend paid for ramen; you paid them back. November's was confirmed, December's wasn't.
    scenes["priya_nov"] = led.add(date(2026, 11, 14), CHECKING, 38.00, "Zelle payment to Priya S",
                                  "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")
    scenes["priya_dec"] = led.add(date(2026, 12, 3), CHECKING, 26.50, "Zelle payment to Priya S",
                                  "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")
    scenes["venmo_pizza"] = led.add(date(2026, 12, 2), CHECKING, 15.00, "VENMO PAYMENT 1038291 \U0001F355",
                                    "TRANSFER_OUT", "TRANSFER_OUT_ACCOUNT_TRANSFER")
    # Two extra December takeout nights push Takeout close to its budget (the demo's "warning").
    led.add(date(2026, 12, 4), CARD, 31.40, "DOORDASH*THAI VILLA", "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT")
    led.add(date(2026, 12, 8), CARD, 27.85, "UBER *EATS PENDING", "FOOD_AND_DRINK", "FOOD_AND_DRINK_RESTAURANT")
    return led, scenes


def build_db(path: Path) -> int:
    """Write the demo database to `path` (replacing it). Returns the number of transactions."""
    path = Path(path)
    path.unlink(missing_ok=True)
    conn = db.connect(path)

    conn.execute("INSERT OR REPLACE INTO settings VALUES ('today', ?)", (DEMO_TODAY,))
    conn.execute("DELETE FROM budgets")
    conn.executemany("INSERT INTO budgets VALUES (?, ?)", DEMO_BUDGETS.items())

    led, scenes = build()
    # Decisions the student already made in earlier months (so the demo has history):
    conn.execute("INSERT INTO category_rules (merchant, category) VALUES ('Maya R', 'Rent')")
    conn.execute("INSERT INTO category_overrides (transaction_id, category, note) VALUES (?, 'Eating out', ?)",
                 (scenes["priya_nov"]["transaction_id"], "paid Priya back for ramen"))
    conn.execute("INSERT INTO splits (transaction_id, people, my_share) VALUES (?, 4, 48.00)",
                 (scenes["lilia"]["transaction_id"],))
    conn.execute("INSERT INTO splits (transaction_id, people, my_share) VALUES (?, 5, 42.00)",
                 (scenes["buddakan"]["transaction_id"],))

    for item_id, account in ACCOUNTS:
        conn.execute("INSERT INTO items (item_id, access_token, institution) VALUES (?, 'demo-no-token', ?)",
                     (item_id, BANKS[item_id]))
        ingest.upsert_account(conn, item_id, BANKS[item_id], account)
    for t in led.rows:
        ingest.upsert_transaction(conn, ITEM_OF[t["account_id"]], t)
    conn.commit()
    conn.close()
    return len(led.rows)


def main() -> None:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "demo.db"
    n = build_db(path)
    print(f"Wrote {n} transactions to {path} (today pinned to {DEMO_TODAY})")


if __name__ == "__main__":
    main()
