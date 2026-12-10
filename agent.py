"""The budget agent: our own reasoning loop around Gemini, using the budget MCP server's tools.

    Gemini decides which tool to call  ->  we call it over MCP  ->  result goes back to Gemini
                                         ^ unless the tool changes data: then we PAUSE and
                                           wait for the user to approve / edit / reject.

Which tools need approval is not hard-coded here: any tool the MCP server does not mark
readOnlyHint=True requires approval. A write tool added to the server later is covered too.

Try it in the terminal:   python agent.py
"""
import asyncio
import json
import os
import shutil
import sys
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path

from google import genai
from google.genai import types
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parent
PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT", "ieor-4570-f26-dp3305-510703")
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
MAX_STEPS = 10  # model calls per user message; stops runaway loops

SYSTEM_PROMPT = """You are MoneyUp, a personal budgeting assistant for one user. You work only through the tools.

Rules:
- Never invent numbers. Every amount you state must come from a tool result in this conversation.
- Today's date is {today}. "This month" means {month}.
- For spending questions use run_query on the `spending` view and sum my_amount (the user's share
  after split bills), with amount > 0, excluding non-spending categories. Call describe_data first
  if you have not seen the schema yet.
- Before filtering by a merchant the user named, call find_merchant to get the exact stored name.
- If a query errors or returns no rows, fix it and try again (check names, columns, dates) before
  concluding the answer is zero.
- To change data (record_split, set_category), just call the tool: the app pauses and shows the user
  an Approve / Edit / Reject card. Do not ask "should I?" in text first. Propose specific values,
  e.g. split 4 ways when 3 friends paid back.
- When asked what needs attention, call get_review_queue and get_budget_status.
- Keep answers short and concrete: amounts as $X.XX, percent of budget, one-line explanation.
- You cannot move money or contact anyone. Bank access is read-only."""


class MCPWorker:
    """Owns one MCP server subprocess. The connection lives inside its own asyncio task
    (MCP's stdio client must be opened and closed in the same task)."""

    def __init__(self, db_path: Path):
        self.params = StdioServerParameters(
            command=sys.executable,
            args=[str(ROOT / "mcp_server" / "budget_server.py")],
            env={**os.environ, "BUDGET_DB": str(db_path)},
        )
        self.session: ClientSession | None = None
        self._ready, self._stop = asyncio.Event(), asyncio.Event()
        self._task: asyncio.Task | None = None
        self._error: BaseException | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._run())
        await self._ready.wait()
        if self._error:
            raise self._error

    async def _run(self) -> None:
        try:
            async with AsyncExitStack() as stack:
                read, write = await stack.enter_async_context(stdio_client(self.params))
                self.session = await stack.enter_async_context(ClientSession(read, write))
                await self.session.initialize()
                self._ready.set()
                await self._stop.wait()
        except BaseException as e:  # surface startup failures to start()
            self._error = e
            self._ready.set()

    async def close(self) -> None:
        self._stop.set()
        if self._task:
            await self._task

    async def call(self, name: str, args: dict) -> dict:
        res = await self.session.call_tool(name, args)
        if res.structuredContent is not None:
            out = res.structuredContent
            return out.get("result", out) if isinstance(out, dict) and set(out) == {"result"} else out
        text = "".join(getattr(c, "text", "") for c in res.content)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"error": text} if res.isError else {"text": text}


@dataclass
class Pending:
    """A paused turn: the model's tool calls, results already computed, and those awaiting approval."""
    calls: list            # every FunctionCall in the model's message, in order
    results: dict          # call id -> result, for calls already executed
    awaiting: list         # FunctionCalls that need the user's decision


@dataclass
class Conversation:
    """One chat session: its own database copy, its own MCP server, its own history."""
    id: str
    db_path: Path
    mcp: MCPWorker
    tools: list = field(default_factory=list)          # MCP tool objects
    needs_approval: set = field(default_factory=set)
    contents: list = field(default_factory=list)       # Gemini conversation history
    pending: Pending | None = None
    today: str = ""
    categories: list = field(default_factory=list)


class BudgetAgent:
    def __init__(self, template_db: Path, work_dir: Path):
        self.client = genai.Client(vertexai=True, project=PROJECT, location=LOCATION,
                                   http_options={"timeout": 120_000})
        self.template_db, self.work_dir = template_db, work_dir
        work_dir.mkdir(parents=True, exist_ok=True)

    # ---------- session lifecycle ----------
    async def new_conversation(self, source_db: Path | None = None) -> Conversation:
        """Start a session. Default: a private copy of the demo data. With source_db, use that
        (already session-private) database directly, e.g. one filled from a Plaid connection."""
        cid = uuid.uuid4().hex[:12]
        if source_db is None:
            db_path = self.work_dir / f"session_{cid}.db"
            shutil.copy(self.template_db, db_path)  # each visitor gets a private copy of the demo data
        else:
            db_path = Path(source_db)
        worker = MCPWorker(db_path)
        await worker.start()
        conv = Conversation(id=cid, db_path=db_path, mcp=worker)
        conv.tools = (await worker.session.list_tools()).tools
        conv.needs_approval = {t.name for t in conv.tools
                               if not (t.annotations and t.annotations.readOnlyHint)}
        info = await worker.call("describe_data", {})
        conv.today, conv.categories = info["today"], info["categories"]
        return conv

    async def close_conversation(self, conv: Conversation) -> None:
        await conv.mcp.close()
        conv.db_path.unlink(missing_ok=True)

    def _config(self, conv: Conversation) -> types.GenerateContentConfig:
        decls = [types.FunctionDeclaration(name=t.name, description=t.description or "",
                                           parameters_json_schema=t.inputSchema) for t in conv.tools]
        return types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT.format(today=conv.today, month=conv.today[:7]),
            tools=[types.Tool(function_declarations=decls)],
            thinking_config=types.ThinkingConfig(include_thoughts=True),  # reasoning summaries for the UI
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),  # we run the loop
        )

    # ---------- the loop ----------
    async def send(self, conv: Conversation, text: str) -> list[dict]:
        if conv.pending:
            return [{"type": "error", "text": "Please approve or reject the pending action first."}]
        conv.contents.append(types.Content(role="user", parts=[types.Part.from_text(text=text)]))
        return await self._run(conv)

    async def decide(self, conv: Conversation, decisions: dict) -> list[dict]:
        """decisions: call_id -> {"action": "approve"|"reject", "args": {...edited args, optional}}"""
        p, events = conv.pending, []
        if not p:
            return [{"type": "error", "text": "Nothing is waiting for approval."}]
        for fc in p.awaiting:
            d = decisions.get(fc.id, {"action": "reject"})
            if d.get("action") == "approve":
                args = {**dict(fc.args or {}), **(d.get("args") or {})}
                result = await conv.mcp.call(fc.name, args)
                edited = args != dict(fc.args or {})
                events.append({"type": "tool", "name": fc.name, "args": args, "result": result,
                               "approval": "edited" if edited else "approved"})
                result = {**result, "approved_by_user": True}  # so the model reports it as done
                if edited:
                    result["note"] = f"The user edited the arguments before approving: {args}"
            else:
                result = {"error": "The user rejected this action. Do not retry it unless they ask.",
                          "reason": d.get("reason")}
                events.append({"type": "tool", "name": fc.name, "args": dict(fc.args or {}),
                               "result": result, "approval": "rejected"})
            p.results[fc.id] = result
        conv.pending = None
        self._append_results(conv, p.calls, p.results)
        return events + await self._run(conv)

    async def _describe_txn(self, conv, transaction_id) -> dict | None:
        """Transaction details for the approval card (read-only lookup via the MCP server)."""
        if not transaction_id or not str(transaction_id).replace("_", "").isalnum():
            return None
        r = await conv.mcp.call("run_query", {"sql": (
            "SELECT date, merchant, description, amount, category, account_name FROM spending "
            f"WHERE transaction_id = '{transaction_id}'")})
        rows = r.get("rows") or []
        return dict(zip(r["columns"], rows[0])) if rows else None

    def _append_results(self, conv, calls, results) -> None:
        # All results for one model message go back together, in the order the calls were made.
        parts = [types.Part(function_response=types.FunctionResponse(
            id=fc.id, name=fc.name, response=results[fc.id] if isinstance(results[fc.id], dict)
            else {"result": results[fc.id]})) for fc in calls]
        conv.contents.append(types.Content(role="user", parts=parts))

    async def _run(self, conv: Conversation) -> list[dict]:
        events = []
        for _ in range(MAX_STEPS):
            resp = await self.client.aio.models.generate_content(
                model=MODEL, contents=conv.contents, config=self._config(conv))
            content = resp.candidates[0].content if resp.candidates else None
            if content is None or not content.parts:
                events.append({"type": "text", "text": "(The model returned no answer. Please rephrase.)"})
                return events
            conv.contents.append(content)  # unchanged: keeps Gemini's thought signatures intact
            for part in content.parts:
                if part.thought and part.text:
                    events.append({"type": "thought", "text": part.text})
                elif part.text:
                    events.append({"type": "text", "text": part.text})

            calls = [p.function_call for p in content.parts if p.function_call]
            if not calls:
                return events  # final answer

            for i, fc in enumerate(calls):  # some SDK versions leave ids empty; we need them
                if not fc.id:
                    fc.id = f"call_{len(conv.contents)}_{i}"
            results, awaiting = {}, []
            for fc in calls:
                if fc.name in conv.needs_approval:
                    awaiting.append(fc)
                else:
                    results[fc.id] = await conv.mcp.call(fc.name, dict(fc.args or {}))
                    events.append({"type": "tool", "name": fc.name, "args": dict(fc.args or {}),
                                   "result": results[fc.id]})
            if awaiting:  # HUMAN-IN-THE-LOOP: stop here until the user decides
                conv.pending = Pending(calls=calls, results=results, awaiting=awaiting)
                events.append({"type": "approval", "calls": [
                    {"id": fc.id, "name": fc.name, "args": dict(fc.args or {}),
                     "transaction": await self._describe_txn(conv, (fc.args or {}).get("transaction_id"))}
                    for fc in awaiting]})
                return events
            self._append_results(conv, calls, results)
        events.append({"type": "text", "text": f"(Stopped after {MAX_STEPS} steps. Please narrow the question.)"})
        return events


# ---------- terminal chat for quick testing ----------
async def _cli() -> None:
    agent = BudgetAgent(ROOT / "demo.db", Path(os.getenv("TMPDIR", "/tmp")) / "budget_agent")
    conv = await agent.new_conversation()
    print(f"Budget agent ({MODEL}), demo data, today = {conv.today}. Ctrl-D to quit.\n")
    try:
        while True:
            try:
                text = input("you> ").strip()
            except EOFError:
                break
            events = await agent.send(conv, text)
            while True:
                for e in events:
                    if e["type"] == "tool":
                        print(f"  [tool] {e['name']}({e['args']}) {e.get('approval', '')}")
                    elif e["type"] in ("text", "error"):
                        print(f"agent> {e['text']}")
                approval = next((e for e in events if e["type"] == "approval"), None)
                if not approval:
                    break
                decisions = {}
                for c in approval["calls"]:
                    ans = input(f"  APPROVE {c['name']}({c['args']})? [y/n] ").strip().lower()
                    decisions[c["id"]] = {"action": "approve" if ans.startswith("y") else "reject"}
                events = await agent.decide(conv, decisions)
    finally:
        await agent.close_conversation(conv)


if __name__ == "__main__":
    asyncio.run(_cli())
