# Budgeting agent

Personal budgeting tool: syncs bank transactions via Plaid, categorizes them, tracks
budgets, handles split bills, and (planned) an agent that suggests free events when
spending nears a budget. Also a portfolio project, so keep code and explanations
clean and interview-ready.

## Start of every session
- Read `process_notes`. The owner writes new requirements and design questions there,
  sometimes without mentioning them in chat. Point out anything new or unaddressed.

## Layout
- `db.py` SQLite schema, default budgets/settings. Reports read the `spending` view (`my_amount` = share after splits).
- `categories.py` rules mapping Plaid categories to ours. `NON_SPENDING` never counts toward budgets.
- `sync.py` Plaid `/transactions/sync` with a stored cursor, then re-applies categories.
- `splits.py` flags unusually large dining/takeout charges and records the user's share.
- `budget.py` budgets, settings, monthly status.
- `link_sandbox.py` connects a Plaid Sandbox bank (`--demo`, `--add-demo`).

## Conventions
- Plaid amounts: positive = money out, negative = money in.
- Run with `.venv/bin/python`. Keys live in `.env` (never read, print or commit it).
- Use plain code for anything predictable; LLM only for judgment calls; "agent" only for the free-events part.
