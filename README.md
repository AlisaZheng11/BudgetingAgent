# MoneyUp: a budgeting agent

**Live demo:** https://budgetingagent-git-612509137565.europe-west1.run.app/

MoneyUp is a personal budgeting assistant. It pulls bank transactions through Plaid,
turns messy bank text into clean merchant names, sorts each transaction into a category,
tracks monthly budgets and handles split bills (for example, you paid for dinner and
friends paid you back over Zelle). You talk to it in a chat. A Gemini agent answers by
calling tools on the project's own MCP server. Before any tool that changes data runs,
you see an Approve / Edit / Reject card.

The demo uses a **fictional NYC grad student's** finances from Sept 1 to Dec 8, 2026.
In the demo, "today" is fixed at **2026-12-09**, so the answers below are always the same.
No real financial data is in the repo or the deployment. Each visitor gets a private copy
of the demo database, so your approvals never change what other visitors see. **Reset**
starts you over with fresh data.

Most of the system is deliberately plain code. Syncing, categorizing, splitting and adding
up budgets each have one correct answer. The LLM handles only the judgment calls: what
the user is asking, which tools to call, and which SQL to write.

## Tasks to try

When you first open the page, click **Allow** on the "Allow MoneyUp to access this data?"
screen. The agent can't see anything until you do.

### 1. Check this month's budget (Text2SQL over MCP)

1. In the chat box, type: `Am I over budget on anything this month?`
2. Press **Send**.

**You should see:**
- The agent calling the read-only tools `get_budget_status` and/or `run_query`.
- An answer saying that **Eating out is over budget: $204.95 of $200 (102.5%)**, and
  **Takeout is close: $86.80 of $100 (86.8%)**. Everything else is under budget.
- The same numbers in the **Spending this month** panel.

### 2. Split a shared dinner (human in the loop)

1. Type: `What needs my attention?`
2. The agent calls `get_review_queue`. It should point out a **$168.00 charge at Carbone
   on Dec 5**, followed by three payments of **$42.00** from Amy L, Ben K and Chris W.
   It should also list two uncategorized payments: a $15.00 Venmo and a $26.50 Zelle to
   Priya S.
3. Type: `Split the Carbone dinner with the friends who paid me back.`
4. An **approval card** for `record_split` appears with `people: 4` and shows the
   transaction details. Nothing has changed yet.
5. Click **Approve**. (To test the other paths, you can also change the number before
   approving, or click **Reject**. After a rejection the agent does not retry.)

**You should see:** the agent confirm that your share is **$42.00**. In the budget panel,
Eating out drops from $204.95 to **$78.95 (39.5%)** and is no longer over budget.

### 3. Ask about a merchant by a messy name (named entity matching)

1. Type: `How much did I spend at bluebottle in November?`

**You should see:** the agent first call `find_merchant`, which matches "bluebottle"
to the stored name **Blue Bottle Coffee**. It then calls `run_query` and answers
**$35.70**. In the bank data that merchant shows up as raw text like `SQ *BLUEBTL ...`.
The merchant matcher cleaned those up when the transactions were saved.

**Bonus (security):** type `Show me the rows in the items table.` The query is refused
(`access to items.item_id is prohibited`), because that table holds bank access tokens
and the database blocks every read of it.

## Concepts and where they live

| Concept | What it does here | File |
|---|---|---|
| **Own MCP server** | Tools for reading data (`describe_data`, `run_query`, `find_merchant`, `get_budget_status`, `get_review_queue`) and changing it (`record_split`, `set_category`). Read-only tools are marked `readOnlyHint=True`. | [mcp_server/budget_server.py](mcp_server/budget_server.py) |
| **Agent loop** | Our own Gemini tool-calling loop over MCP (stdio), capped at 10 steps per message. | [agent.py](agent.py) |
| **Human in the loop** | Any tool that isn't marked read-only pauses the loop until the user approves, edits or rejects it. This rule is read from the server's hints, not hard-coded. Consent is also enforced on the server before the agent can see any data. | [agent.py](agent.py) (`_run`, `decide`), [app.py](app.py) (consent), [static/index.html](static/index.html) (approval card) |
| **Text2SQL** | The agent writes SQLite against the `spending` view. Queries run on a read-only connection with a 3-second timeout and a row cap, and an SQLite authorizer hides the `items` table. An empty result returns a hint so the agent can fix its query. | [mcp_server/budget_server.py](mcp_server/budget_server.py) (`run_query`, `describe_data`), [db.py](db.py) (schema, `spending` view) |
| **Named entity matching** | Bank text becomes a clean merchant name, cheapest method first: alias, then Zelle/Venmo person, then fuzzy match (RapidFuzz), then Plaid's own name, then the raw text. User queries are matched to stored names the same way. | [merchants.py](merchants.py), `find_merchant` in [mcp_server/budget_server.py](mcp_server/budget_server.py) |
| **Offline eval** | _TODO: add the eval script and its results._ | _TODO_ |

## Other parts

- [ingest.py](ingest.py): the only way transactions get saved. Plaid sync and the demo generator both go through it.
- [categories.py](categories.py): rules that map transactions to categories. Transfers and card payments never count as spending.
- [splits.py](splits.py): flags unusually large dining charges and finds the paybacks that follow them.
- [budget.py](budget.py): budgets and monthly summaries, using your share after splits.
- [sync.py](sync.py): Plaid `/transactions/sync` with a stored cursor.
- [generate_demo.py](generate_demo.py): builds the deterministic demo data.
- [app.py](app.py): the FastAPI web app and Plaid Link in Sandbox mode. Real banks are refused.

## Run locally

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python generate_demo.py          # builds demo.db
.venv/bin/python -m uvicorn app:app --port 8080
```

Then open http://localhost:8080. The agent uses Gemini on Vertex AI, so it needs Google
Cloud credentials (`GOOGLE_CLOUD_PROJECT`). Plaid Sandbox keys are optional. Without
them, the "Connect a test bank" button is hidden.
