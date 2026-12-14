# MoneyUp Design

## User story

As a person who wants to build up my financial awareness, I want to know exactly where my money goes across all my bank accounts, so that I can stay within my budget without hours of manual tracking.

MoneyUp is created to track monthly spending across different bank accounts, categorize it, and split the amount based on the number of people who shared the bill with simple clicks. 

It is also designed to help people who already budget, but find that tracking spending across different accounts takes so much time that it discourages the habit in this busy world. In addition to the basic budgeting feature, this agent is an interactive tool that lets users ask questions about all their bank accounts in plain English. 

## Design

### Overview

```mermaid
flowchart LR
    U[User] <--> A["Agent loop (agent.py)<br/>MCP client"]
    A <-->|which tool to call?| G[Gemini]
    A <-->|MCP over stdio| M

    subgraph M [My MCP server]
        R["Read tools<br/>run_query · find_merchant<br/>get_budget_status · get_review_queue"]
        W["Write tools (need approval)<br/>record_split · set_category"]
    end

    M --> DB[(SQLite)]
    P[Plaid Sandbox] -->|sync| DB
```

Everything starts in the web browser. All of the user's requests are sent to the agent loop by FastAPI. The loop sends the conversation to Gemini, which decides which tool to call. The loop then calls that tool on my own MCP server, which reads or writes data in SQLite, and sends the result back to Gemini. Besides the demo database I built in SQLite, MoneyUp can connect to Plaid Sandbox, whose transactions are synced into SQLite. This gives a more realistic view of how the agent works when connected to real bank accounts.

### Tools the agent can use (MCP server)

| Tool | Access | Purpose |
|---|---|---|
| `describe_data` | READ | Shows Gemini the schema, the category list and the budgets. |
| `run_query` | READ | Runs the query that Gemini writes based on users' plain-English questions. |
| `find_merchant` | READ | Matches the store names typed by users with standard store names. |
| `get_budget_status` | READ | Compares the spending with the budget. |
| `get_review_queue` | READ | Identifies spending that needs users' review. |
| `record_split` | WRITE | Saves the user's share of a shared bill. |
| `set_category` | WRITE | Changes a category, optionally remembered for that merchant. |

No tool can move money or contact anyone. The Plaid connection is read-only.

### Concepts used

- Human-in-the-loop (agent.py): Every tool that changes data, such as recording a split or changing a category, needs the user's approval. When Gemini calls one, the agent loop pauses and asks the user to approve/reject/edit, and the tool runs only after the user's input.

- Named entity matching (merchants.py): Transaction names on bank accounts can be messy. Named entity matching turns the raw bank text into a clean merchant name.

- Text2SQL (run_query in mcp_server/budget_server.py): Users can ask the agent about their spending in plain English, and the agent will convert their plain English into SQL queries and run them to get users the answers.

- MCP server (mcp_server/budget_server.py): The agent connects to my MCP server to access the tools. This design prevents the agent from accessing users' banking data directly. 

## Evaluation

There are three things we can evaluate on. First, if the total amount of spending per category is correct. Second, if the agent asks for user's approval before it changes any data. Third, does MoneyUp handle weird merchant names and identify shared bills.

I would create a gold test dataset includes about 50 bank transactions. I will label the category and store name by myself. I will also identify if the transaction is a shared bill and splitit in the correct ways. Then I would as the agent to run on the test dataset to see how it performs. To judge the results, I would use eaxct checks. The labels must match, the total spending must be correct, and every write must ask for approval.


## Token cost

## Token cost

I ran the three tasks from the README and recorded how much each one cost with Gemini 3.8 Flash.

| Task | Cost |
|---|---|
| Check this month's budget | ≈ $0.003 |
| Review and split a shared bill | ≈ $0.044 |
| Ask about a merchant (Text2SQL) | ≈ $0.007 |

A simple question costs less than 1 cent, and reviewing and splitting a bill costs about 4 cents. The split task costs the most because Gemini thinks through which payments belong to which bill. Matching merchant names and assigning categories is plain code, so it costs nothing.

## Metrics

MoneyUp so far analyzes one user's spending data, which I created and stored in SQLite. If MoneyUp is scaled up to serve many users, I would need to switch to a server database like PostgreSQL. Also, the budget for each category is defined for one person. If I scale up, I would need to allow all users to pick their own budgets. I would also want to make sure that all users' data is safe, that the agent is blocked from changing it, and that all users' data is kept separate.

## Risk

The part I was least sure about was Text2SQL. Users may type the merchant names differently. For example, Blue Bottle may be typed in different ways. There is a risk that the SQL query finds nothing and the agent may answer $0. To fix this, I added the find_merchant tool, so the agent looks up the stored name before writing the query. 

I was also unsure if MoneyUp could find shared bills, because the dinner is paid with a credit card at one bank, and friends pay me back through Zelle at another bank days later. Matching paybacks within 7 days of a large charge works. Since it can still flag a big meal that was not shared, MoneyUp only suggests a split and waits for the user's approval.