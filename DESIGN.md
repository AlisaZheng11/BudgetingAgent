# MoneyUp: Design

## User story

> As a grad student in NYC living on a tight stipend, I want to ask plain-English
> questions about my spending and have shared bills and confusing bank entries
> handled for me, **so that** I know where I stand against my budget without
> cleaning up bank data or doing split-bill math by hand.

Bank data is messy, and that makes budgeting harder than it should be:

- **Merchant names are unreadable.** `SQ *BLUEBTL 0423 NY` is Blue Bottle Coffee.
- **Shared bills inflate spending.** I pay $168 for a group dinner, three friends Zelle me
  $42 each, and the bank shows $168 of "Eating out" plus $126 of "income".
- **Bank categories can be wrong.** Plaid saw "Sweetgreen" in `SWEETGREEN INC PAYROLL PPD`
  and guessed "restaurant", but it is a paycheck.
- **Money moving between my own accounts looks like spending or income.** For example,
  paying off the credit card from checking.

MoneyUp fixes the predictable parts with plain code. It uses an LLM agent only where
judgment is needed: understanding the question, choosing tools, writing SQL, and
proposing a split or category for me to approve.

## Design

### Overview

```mermaid
flowchart LR
    U[User in browser] -->|chat, approvals| W["FastAPI web app<br/>app.py"]
    W --> L["Agent loop<br/>agent.py<br/>Gemini 3.8 Flash"]
    L <-->|MCP over stdio| S["Own MCP server<br/>mcp_server/budget_server.py"]
    S -->|"READ: read-only connection<br/>+ SQLite authorizer"| D[("SQLite<br/>session copy")]
    S -->|"WRITE: record_split, set_category<br/>only after user approval"| D
    P["Plaid Sandbox"] -->|transactions/sync| I["sync.py → ingest.py<br/>merchants.py, categories.py"]
    I --> D
```

There is a single agent with a loop I wrote myself on top of Gemini function calling,
so the approval pause is fully under my control. The agent's **only** access to data is
through my own MCP server. The web app starts that server as a subprocess and talks to
it over stdio.

### Data pipeline (plain code, no LLM)

Every transaction, from Plaid or from the demo generator, is saved through `ingest.py`:

1. **Named entity matching** (`merchants.py`) turns the raw bank text into a clean
   merchant name, trying the cheapest method first: known alias → Zelle/Venmo person →
   fuzzy match (RapidFuzz, score ≥ 85) → Plaid's own merchant name → tidied raw text.
   The method used is stored with each transaction.
2. **Categorization** (`categories.py`) applies, in order: rules the user asked to
   remember → name rules (delivery apps → Takeout, brokerages → Investment, P2P out →
   Uncategorized for review) → Plaid's category codes. Transfers, card payments,
   income, reimbursements and investments are `NON_SPENDING` and never count toward
   a budget.
3. **Splits** (`splits.py`) flags dining charges far above the usual amount (relative
   to the median) and finds the Zelle/Venmo paybacks within 7 days of each one.
4. **The `spending` view** (`db.py`) exposes `my_amount`, the user's share after splits.
   All budgets and answers use it.

### Tools the agent can use (MCP server)

| Tool | Access | Purpose |
|---|---|---|
| `describe_data` | READ | Schema guide, categories, budgets, known merchants, "today" |
| `run_query` | READ | Text2SQL: one `SELECT` on the database |
| `find_merchant` | READ | Fuzzy-match a name the user typed to stored merchant names |
| `get_budget_status` | READ | Spent vs. budget per category for a month |
| `get_review_queue` | READ | Possible shared bills (with paybacks) and uncategorized items |
| `record_split` | WRITE | Save the user's share of a shared bill |
| `set_category` | WRITE | Change a category, optionally remembered for that merchant |

No tool can move money or contact anyone. The Plaid connection is read-only.

### How reads and writes are controlled

- **Human-in-the-loop on every write.** The agent loop reads each tool's MCP
  `readOnlyHint`. Any tool not marked read-only pauses the loop, and the UI shows an
  Approve / Edit / Reject card with the transaction's details. The tool runs only after
  approval, with the user's edits if any. On a rejection, the model is told not to
  retry. A write tool added to the server later is covered automatically, because
  there is no hard-coded list.
- **Text2SQL safety is enforced in the database, not in the prompt.** `run_query`
  accepts only `SELECT`/`WITH` statements and opens the database read-only. An SQLite
  authorizer denies every read of the `items` table, which holds the bank access tokens.
  Queries also have a 3-second timeout and a 200-row cap. Asking the agent for the
  `items` table returns `access to items.item_id is prohibited`.
- **Text2SQL self-correction.** An empty result comes back with a note telling the
  model to check spellings with `find_merchant` / `describe_data` before answering $0.
  The system prompt also requires that every number come from a tool result.
- **Consent.** The server returns 403 for every agent endpoint until the visitor clicks
  Allow on the consent screen.
- **Isolation between visitors.** Each browser session gets its own copy of the demo
  database and its own MCP server process. Sessions are capped at 25 and expire after
  30 idle minutes. One grader's approvals never affect another's.
- **No real financial data.** The deployment uses a deterministic fictional dataset
  (`generate_demo.py`, "today" fixed at 2026-12-09). Plaid Link is enabled only with
  Sandbox keys, so only test banks with fake logins can connect.
- **Runaway loops.** The loop stops after 10 model calls per user message.

## Evaluation

The user story is met if the agent (1) gives correct numbers, (2) handles messy names
and shared bills, and (3) never changes data without approval. I would test each of
these as follows.

**Sourcing test cases**

1. **Hand-labeled transactions (gold set, 50–100 rows)** for the deterministic pipeline.
   I would write realistic bank strings myself and label the correct merchant and
   category by hand, never by running my own code. They would focus on the hard cases:
   processor prefixes and store numbers (`SQ *BLUEBTL 0423 NY`), `UBER *EATS` vs.
   `UBER *TRIP`, payroll from a restaurant chain, credit card payments, brokerage
   transfers, Zelle paybacks vs. Zelle payments, and merchants the matcher has never
   seen.
2. **Questions with known answers** for the agent. Because the demo data is
   deterministic, every answer is fixed and can be computed with plain SQL. Examples:
   "Am I over budget this month?" → Eating out $204.95 of $200. "How much at
   bluebottle in November?" → $35.70. "Split the Carbone dinner" → a 4-way split, share
   $42.00. Each test is a question plus the expected tool calls and numbers.
3. **Phrasing variations.** The same questions reworded (typos, "last month" vs.
   "November", merchant nicknames) to test robustness.
4. **Real usage.** Questions I or test users actually ask, added to the set whenever
   the agent gets one wrong.

**Judging behavior, with deterministic checks only**

- Pipeline: exact match of merchant and category against the labels. Report overall
  accuracy, a per-category confusion table, and a list of failures.
- Agent answers: every expected number appears in the final answer (after normalizing
  `$` and commas), and no number is stated that isn't in a tool result.
- Process: the expected tools were called (e.g. `find_merchant` before filtering by a
  merchant), and **every write tool call produced an approval card before it ran**.
  That one must hold in 100% of runs.
- Database state after approving: e.g. the split row exists with `my_share = 42.0`.
  After a rejection, nothing changed.
- The model is not deterministic, so run each agent test several times and report
  pass@1 and pass^k (passes in all k runs).

I ran the three README tasks this way while writing this document. All three gave the
expected numbers and tool sequences, and the split went through only after approval.

## Token cost

Measured on the deployed model (Gemini 3.8 Flash on Vertex AI) by recording
`usage_metadata` for every model call while running the three README tasks on the demo
data. Price: $0.75 per 1M input tokens and $3.75 per 1M output tokens, with thinking
tokens billed as output (introductory Vertex AI rate through Dec 31, 2026).

| Task | Model calls | Input tokens | Output + thinking | Cost |
|---|---|---|---|---|
| "Am I over budget this month?" | 2 | 2,053 | 417 | ≈ $0.003 |
| "What needs my attention?" + approve the Carbone split | 4 | 19,908 | 7,790 | ≈ $0.044 |
| "How much at bluebottle in November?" (Text2SQL) | 4 | 6,232 | 630 | ≈ $0.007 |

**So a typical question costs under 1 cent, and a multi-turn review with an approval
costs about 4–5 cents.** The rates are scheduled to roughly double on Jan 1, 2027,
which would put the costs at about 1 cent and 9 cents.

What drives the cost:
- **Input grows with each step.** The full conversation history and the 7 tool
  definitions are resent on every model call.
- **Thinking tokens dominate the review task** (7,428 of 7,790 output tokens), because
  the model reasons about which paybacks belong to which bill.

Ways to cut it: lower the thinking budget for simple lookups, trim old tool results
from the history, and use context caching for the system prompt and tool definitions.
The data pipeline (merchant matching, categorization, split detection) uses no LLM,
so syncing transactions costs nothing in tokens.

## Metrics

If this scaled to many users, I would track:

**Is it correct and trusted?**
- Approval rate of proposed writes: approved / edited / rejected. A rising edit or
  reject rate means the proposals are getting worse.
- Share of transactions that end up `Uncategorized` or corrected by the user, per
  category and per merchant-matching method (alias / fuzzy / raw).
- Text2SQL health: query error rate, empty-result rate, retries per question.
- Thumbs up / down on answers, plus the offline eval score on every release.

**Is it useful?**
- Weekly active users, questions per user, and how many review-queue items get
  resolved.
- Users who stay within budget over time compared with their first month.

**Is it fast and affordable?**
- Latency per answer (p50 / p95) and model calls per answer, including how often the
  10-step limit is hit.
- Tokens and cost per user per month.
- Plaid sync failures and delay from bank to app.

**Is it safe?**
- Any write without an approval (alert; should be zero).
- Denied `run_query` attempts on hidden tables, and blocked non-`SELECT` statements.

## Risks

**1. Would the approval pause work with Gemini's function calling?**
Gemini can return several tool calls in one message, some reads and some writes, and
it expects all their results back together. It also attaches "thought signatures" that
break if the history is modified. I wrote my own loop instead of using automatic
function calling: run the reads, hold the writes, store the paused turn, then send
all results back in the original order after the user decides. The model's messages
are appended to the history unchanged. **Outcome:** it works. Approve, edit and reject
all resume the conversation correctly, and rejected actions are not retried.

**2. Would Text2SQL give wrong answers without any error?**
The usual failure is not broken SQL. It is a query that runs fine but returns nothing
because a merchant or category is spelled differently from what is stored, so the
model answers "$0". **Outcome:** I added `find_merchant` (fuzzy name lookup), a schema
guide in `describe_data`, and a note on every empty result telling the model to check
names. The model now looks up the stored name before filtering. For example,
"bluebottle" becomes Blue Bottle Coffee, and the answer is $35.70.

**3. Could the LLM read secrets through SQL?**
`run_query` gives the model raw SQL access to a database that also holds Plaid access
tokens. A prompt rule like "don't read the items table" could be bypassed. **Outcome:**
the database enforces it: the connection is read-only and an authorizer denies any
read of `items`, whatever the SQL says, including joins and subqueries.

**4. Would shared bills be detected correctly?**
The dinner is charged to a credit card at one bank, and the paybacks arrive in checking
at another bank days later. **Outcome:** matching by time window (7 days) and comparing
to the usual charge size works on the demo data. It can still flag a large meal that
wasn't shared, which is why it only proposes a split and never records one
automatically.

**5. Would per-visitor MCP subprocesses work on Cloud Run?**
Each session starts its own MCP server process, and the MCP stdio client has to be
opened and closed in the same asyncio task. **Outcome:** each MCP connection runs in
its own task (`MCPWorker`), and the session cap plus the idle timeout keep memory
bounded. This is the setup the Cloud Run deployment runs. The limitation is that
sessions live in memory on one instance, so scaling to many instances would need
sticky sessions or a shared session store.
