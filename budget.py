"""Manage budgets and see where you stand.

    python budget.py                          # this month: spent vs. budget
    python budget.py status 2026-10           # a past month
    python budget.py set "Eating out" 250     # add or change a budget
    python budget.py remove Shopping          # stop budgeting a category
    python budget.py settings                 # show split-detection settings
    python budget.py settings split_min_amount 50
"""
import sys

import db
from categories import FIXED_COSTS, NON_SPENDING


def month_summary(conn, month: str) -> dict:
    """Spending vs. budget for one month (YYYY-MM), using your share after splits.
    Shared by this CLI and the MCP server, so both always report the same numbers."""
    spent = dict(conn.execute(
        f"""SELECT category, ROUND(SUM(my_amount), 2) FROM spending
            WHERE strftime('%Y-%m', date) = ? AND amount > 0
              AND category NOT IN ({','.join('?' * len(NON_SPENDING))})
            GROUP BY category""",
        (month, *NON_SPENDING),
    ).fetchall())
    budgets = dict(conn.execute("SELECT category, monthly_limit FROM budgets").fetchall())
    rows = []
    for category, limit in budgets.items():
        amount = spent.get(category, 0.0)
        pct = round(amount / limit * 100, 1) if limit else 0.0
        if pct > 100:
            status = "over"
        elif pct >= 80 and category not in FIXED_COSTS:
            status = "close"
        else:
            status = "ok"
        rows.append({
            "category": category, "spent": amount, "budget": limit,
            "remaining": round(limit - amount, 2), "percent_used": pct,
            "status": status,
        })
    rows.sort(key=lambda r: -r["percent_used"])
    invested = conn.execute(
        "SELECT COALESCE(ROUND(SUM(amount), 2), 0) FROM transactions WHERE category = 'Investment' "
        "AND strftime('%Y-%m', date) = ?",
        (month,),
    ).fetchone()[0]
    return {
        "month": month,
        "budgets": rows,
        "no_budget_set": {c: v for c, v in sorted(spent.items(), key=lambda kv: -kv[1]) if c not in budgets},
        "invested": invested,
        # Every spending category counts toward the total, budgeted or not.
        "total_spent": round(sum(spent.values()), 2),
        "total_budget": round(sum(budgets.values()), 2),
    }


def status(conn, month: str) -> None:
    summary = month_summary(conn, month)
    print(f"Spending for {month} (your share, after splits)\n")
    for r in summary["budgets"]:
        bar = "#" * min(20, round(r["percent_used"] / 5)) + "." * max(0, 20 - round(r["percent_used"] / 5))
        flag = {"over": "  OVER", "close": "  close", "ok": ""}[r["status"]]
        print(f"  {r['category']:<15} [{bar}] ${r['spent']:>8.2f} / ${r['budget']:>7.2f}  {r['percent_used']:5.0f}%{flag}")
    if summary["no_budget_set"]:
        print("\n  No budget set:")
        for category, amount in summary["no_budget_set"].items():
            print(f"  {category:<15} ${amount:>8.2f}")
    print(f"\n  Total spent: ${summary['total_spent']:.2f} (budgets add up to ${summary['total_budget']:.2f})")
    if summary["invested"]:
        print(f"\n  Invested this month (not counted as spending): ${summary['invested']:.2f}")


def main() -> None:
    conn = db.connect()
    args = sys.argv[1:]
    if not args or args[0] == "status":
        status(conn, args[1] if len(args) > 1 else db.today(conn).strftime("%Y-%m"))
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
