"""Review charges that look like a shared bill and record your share.

    python splits.py                     # review flagged charges one by one
    python splits.py list                # show every split you've recorded
    python splits.py set <id> 4          # split any transaction 4 ways
    python splits.py set <id> '$35.50'   # or record your exact share
    python splits.py undo <id>           # forget a decision (it gets flagged again)

<id> is the short ID in [brackets] shown by `list` and in reviews (the end of Plaid's ID).
"""
import statistics
import sys

import db

REIMBURSEMENT_WINDOW_DAYS = 7


def find_candidates(conn) -> list:
    """Unreviewed charges much larger than your usual charge in that category."""
    categories = [c.strip() for c in db.get_setting(conn, "split_categories").split(",") if c.strip()]
    min_amount = float(db.get_setting(conn, "split_min_amount"))
    multiple = float(db.get_setting(conn, "split_median_multiple"))

    candidates = []
    for category in categories:
        rows = conn.execute(
            """SELECT t.* FROM transactions t
               WHERE t.category = ? AND t.amount > 0 AND t.date >= date(?, '-90 days')""",
            (category, db.today(conn).isoformat()),
        ).fetchall()
        if not rows:
            continue
        typical = statistics.median(r["amount"] for r in rows)
        threshold = max(min_amount, multiple * typical)
        reviewed = {r[0] for r in conn.execute("SELECT transaction_id FROM splits")}
        candidates += [r for r in rows if r["amount"] >= threshold and r["transaction_id"] not in reviewed]
    return sorted(candidates, key=lambda r: r["date"])


def nearby_paybacks(conn, txn) -> list:
    """Zelle/Venmo money that arrived within a week after the charge."""
    return conn.execute(
        """SELECT * FROM transactions
           WHERE category = 'Reimbursement'
             AND date BETWEEN ? AND date(?, ?)
           ORDER BY date""",
        (txn["date"], txn["date"], f"+{REIMBURSEMENT_WINDOW_DAYS} days"),
    ).fetchall()


def record(conn, txn_id: str, amount: float, answer: str) -> str:
    """answer is a number of people ('4') or an exact share ('$35.50')."""
    answer = answer.strip()
    if answer.startswith("$"):
        share = float(answer[1:])
        if not 0 <= share <= amount:
            raise ValueError(f"your share must be between $0 and ${amount:.2f}")
        people = 0  # 0 = custom amount rather than an even split
    else:
        people = int(answer)
        if people < 1:
            raise ValueError("number of people must be at least 1")
        share = round(amount / people, 2)
    conn.execute(
        "INSERT OR REPLACE INTO splits (transaction_id, people, my_share) VALUES (?, ?, ?)",
        (txn_id, people, share),
    )
    conn.commit()
    return f"recorded your share as ${share:.2f}" + (f" (split {people} ways)" if people > 1 else "")


def describe(txn) -> str:
    # Plaid IDs from one account share a long common start, so the END is what's distinctive.
    raw = txn["name"] if "name" in txn.keys() else txn["description"]
    return f"{txn['date']}  {txn['merchant'] or raw:<28} ${txn['amount']:>8.2f}  [{txn['transaction_id'][-8:]}]"


def review(conn) -> None:
    candidates = find_candidates(conn)
    if not candidates:
        print("Nothing to review. No unusually large shared-looking charges.")
        return
    print(f"{len(candidates)} charge(s) look larger than usual. Were any of them shared?\n")
    for txn in candidates:
        print(describe(txn))
        paybacks = nearby_paybacks(conn, txn)
        suggestion = None
        if paybacks:
            print(f"  {len(paybacks)} payment(s) came in within a week afterwards:")
            for p in paybacks:
                print(f"    {p['date']}  {p['name']}  +${-p['amount']:.2f}")
            suggestion = str(len(paybacks) + 1)
        prompt = "  How many people split it? (number, $ for exact share, 1 = all mine, s = skip)"
        prompt += f" [{suggestion}]: " if suggestion else ": "
        while True:
            answer = input(prompt).strip().lower() or (suggestion or "")
            if answer in ("s", ""):
                print("  skipped, will ask again next time\n")
                break
            try:
                print("  " + record(conn, txn["transaction_id"], txn["amount"], answer) + "\n")
                break
            except ValueError as e:
                print(f"  {e}")


def find_txn(conn, short_id: str):
    rows = conn.execute(
        "SELECT * FROM transactions WHERE transaction_id LIKE ?", ("%" + short_id,)
    ).fetchall()
    if len(rows) != 1:
        raise SystemExit(f"{len(rows)} transactions end with {short_id!r}. Use more characters.")
    return rows[0]


def main() -> None:
    conn = db.connect()
    args = sys.argv[1:]
    if not args:
        review(conn)
    elif args[0] == "list":
        rows = conn.execute(
            "SELECT * FROM spending WHERE split_people IS NOT NULL ORDER BY date DESC"
        ).fetchall()
        for r in rows:
            how = "custom" if r["split_people"] == 0 else f"{r['split_people']} ways"
            print(f"{describe(r)}  ->  you: ${r['my_amount']:.2f} ({how})")
        if not rows:
            print("No splits recorded yet.")
    elif args[0] == "set" and len(args) == 3:
        txn = find_txn(conn, args[1])
        print(describe(txn))
        print(record(conn, txn["transaction_id"], txn["amount"], args[2]))
    elif args[0] == "undo" and len(args) == 2:
        txn = find_txn(conn, args[1])
        conn.execute("DELETE FROM splits WHERE transaction_id = ?", (txn["transaction_id"],))
        conn.commit()
        print(f"Removed split for {describe(txn)}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
