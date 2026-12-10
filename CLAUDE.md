# Budgeting agent

Personal budgeting tool: syncs bank transactions via Plaid, categorizes them, tracks
budgets, handles split bills, and (planned) an agent that suggests free events when
spending nears a budget. Also a portfolio project, so keep code and explanations
clean and interview-ready.

## Start of every session
- Read `process_notes`. The owner writes new requirements and design questions there,
  sometimes without mentioning them in chat. Point out anything new or unaddressed.

## Layout
- `db.py` SQLite schema, migrations, pinned `today()`. Reports read the `spending` view (`my_amount` = share after splits). `BUDGET_DB` picks the file (`budget.db` personal, `demo.db` demo).
- `ingest.py` the ONLY way transactions get saved (Plaid sync and demo generator both use it).
- `merchants.py` named entity matching: messy bank text -> clean merchant (alias, p2p, fuzzy, plaid, raw).
- `categories.py` rules mapping to our categories. `NON_SPENDING` never counts toward budgets; P2P out -> `Uncategorized` for review.
- `sync.py` Plaid `/transactions/sync` with a stored cursor.
- `generate_demo.py` deterministic demo data -> `demo.db` (today pinned to 2026-12-09).
- `splits.py` flags unusually large dining/takeout charges; `budget.py` budgets and `month_summary()`.
- `mcp_server/budget_server.py` MCP server (stdio). Read-only tools have `readOnlyHint=True`; the agent loop must require approval for all others. `run_query` uses a read-only connection plus an SQLite authorizer that hides `items` (access tokens).
- `link_sandbox.py` connects a Plaid Sandbox bank (`--demo`, `--add-demo`).

## Class final project (demo video due 2026-12-10 6:10pm ET; code, DESIGN.md, deploy until 2026-12-13)
Requirements are in `final project ideas.docx` (not committed). Concepts: own MCP server, human-in-the-loop, Text2SQL, named entity matching, offline eval. No real financial data in the repo or the deployment.

## Conventions
- Plaid amounts: positive = money out, negative = money in.
- Run with `.venv/bin/python`. Keys live in `.env` (never read, print or commit it).
- Use plain code for anything predictable; LLM only for judgment calls; "agent" only for the free-events part.
