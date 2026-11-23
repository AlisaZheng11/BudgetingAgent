"""Manage budgets and see where you stand.

    python budget.py                          # this month: spent vs. budget
    python budget.py status 2026-10           # a past month
    python budget.py set "Eating out" 250     # add or change a budget
    python budget.py remove Shopping          # stop budgeting a category
    python budget.py settings                 # show split-detection settings
    python budget.py settings split_min_amount 50
"""
import sys
from datetime import date

import db
from categories import NON_SPENDING


def status(conn, month: str) -> None:
    spent = dict(conn.execute(
        f"""SELECT category, SUM(my_amount) FROM spending
            WHERE strftime('%Y-%m', date) = ? AND amount > 0
              AND category NOT IN ({','.join('?' * len(NON_SPENDING))})
            GROUP BY category""",
        (month, *NON_SPENDING),
    ).fetchall())
    budgets = dict(conn.execute("SELECT category, monthly_limit FROM budgets").fetchall())

    print(f"Spending for {month} (your share, after splits)\n")
    for category in sorted(budgets, key=lambda c: -spent.get(c, 0) / budgets[c]):
        amount, limit = spent.get(category, 0.0), budgets[category]
        pct = amount / limit * 100 if limit else 0
        bar = "#" * min(20, round(pct / 5)) + "." * max(0, 20 - round(pct / 5))
        flag = "  OVER" if pct > 100 else "  close" if pct >= 80 else ""
        print(f"  {category:<15} [{bar}] ${amount:>8.2f} / ${limit:>7.2f}  {pct:5.0f}%{flag}")

    unbudgeted = {c: v for c, v in spent.items() if c not in budgets}
    if unbudgeted:
        print("\n  No budget set:")
        for category, amount in sorted(unbudgeted.items(), key=lambda kv: -kv[1]):
            print(f"  {category:<15} ${amount:>8.2f}")

    invested = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE category = 'Investment' AND strftime('%Y-%m', date) = ?",
        (month,),
    ).fetchone()[0]
    if invested:
        print(f"\n  Invested this month (not counted as spending): ${invested:.2f}")


def main() -> None:
    conn = db.connect()
    args = sys.argv[1:]
    if not args or args[0] == "status":
        status(conn, args[1] if len(args) > 1 else date.today().strftime("%Y-%m"))
    elif args[0] == "set" and len(args) == 3:
        conn.execute("INSERT OR REPLACE INTO budgets VALUES (?, ?)", (args[1], float(args[2])))
        conn.commit()
        print(f"Budget for {args[1]}: ${float(args[2]):.2f}/month")
    elif args[0] == "remove" and len(args) == 2:
        conn.execute("DELETE FROM budgets WHERE category = ?", (args[1],))
        conn.commit()
        print(f"Removed budget for {args[1]}")
    elif args[0] == "settings":
        if len(args) == 3:
            if args[1] not in db.DEFAULT_SETTINGS:
                raise SystemExit(f"Unknown setting. Options: {', '.join(db.DEFAULT_SETTINGS)}")
            conn.execute("UPDATE settings SET value = ? WHERE key = ?", (args[2], args[1]))
            conn.commit()
        for key, value in conn.execute("SELECT key, value FROM settings"):
            print(f"  {key} = {value}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
