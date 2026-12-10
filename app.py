"""Web app: chat page + JSON API around the budget agent.

    uvicorn app:app --reload --port 8080     then open http://localhost:8080

Every browser session gets its own copy of the demo database and its own MCP server
process, so one visitor's approvals never change what another visitor sees.

Two permissions, both enforced here on the server (not just in the page):
  1. Agent consent: nothing reaches the agent until the visitor clicks Allow.
  2. Bank -> app: a visitor can connect a Plaid *Sandbox* test bank through Plaid Link
     (Plaid's own login + consent screen). Production banks are refused by design.
"""
import asyncio
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse

import db
import generate_demo
import ingest
from agent import MODEL, ROOT, BudgetAgent, Conversation

TEMPLATE_DB = Path(os.getenv("DEMO_DB", ROOT / "demo.db"))
WORK_DIR = Path(os.getenv("SESSION_DIR", "/tmp/budget_agent_sessions"))
SESSION_TTL = 30 * 60      # idle sessions are cleaned up after 30 minutes
MAX_SESSIONS = 25          # each session is a small subprocess; cap them
COOKIE = "budget_sid"
DEMO_SOURCE = "Demo: fictional grad student"


@dataclass
class Session:
    conv: Conversation
    last_used: float
    lock: asyncio.Lock
    consented: bool = False
    source: str = DEMO_SOURCE


agent: BudgetAgent | None = None
sessions: dict[str, Session] = {}


def plaid_available() -> bool:
    """Plaid Link is offered only with Sandbox keys. Real banks are never connected in this demo."""
    return bool(os.getenv("PLAID_CLIENT_ID") and os.getenv("PLAID_SECRET")) and \
        os.getenv("PLAID_ENV", "sandbox").lower() == "sandbox"


async def _cleanup_loop():
    while True:
        await asyncio.sleep(60)
        now = time.time()
        for sid, sess in list(sessions.items()):
            if now - sess.last_used > SESSION_TTL:
                sessions.pop(sid, None)
                await agent.close_conversation(sess.conv)  # also deletes the session's database


@asynccontextmanager
async def lifespan(_app):
    global agent
    from dotenv import load_dotenv
    load_dotenv()  # local runs read Plaid Sandbox keys from .env; Cloud Run uses env vars / secrets
    if not TEMPLATE_DB.exists():  # build the deterministic demo data on first start
        generate_demo.build_db(TEMPLATE_DB)
    agent = BudgetAgent(TEMPLATE_DB, WORK_DIR)
    task = asyncio.create_task(_cleanup_loop())
    yield
    task.cancel()
    for sess in sessions.values():
        await agent.close_conversation(sess.conv)


app = FastAPI(title="MoneyUp", lifespan=lifespan)


async def _session(request: Request, response: Response) -> Session:
    sid = request.cookies.get(COOKIE)
    sess = sessions.get(sid)
    if sess is None:
        if len(sessions) >= MAX_SESSIONS:  # evict the least recently used session
            oldest = min(sessions, key=lambda k: sessions[k].last_used)
            await agent.close_conversation(sessions.pop(oldest).conv)
        sid = uuid.uuid4().hex
        sess = Session(conv=await agent.new_conversation(), last_used=time.time(), lock=asyncio.Lock())
        sessions[sid] = sess
        response.set_cookie(COOKIE, sid, httponly=True, samesite="lax", max_age=SESSION_TTL)
    sess.last_used = time.time()
    return sess


def _needs_consent() -> JSONResponse:
    return JSONResponse({"error": "consent_required",
                         "message": "Please allow the agent to access this data first."}, status_code=403)


@app.get("/")
async def index():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/healthz")
async def healthz():
    return {"ok": True, "model": MODEL, "sessions": len(sessions)}


@app.get("/api/state")
async def state(request: Request, response: Response):
    sess = await _session(request, response)
    async with sess.lock:
        status = await sess.conv.mcp.call("get_budget_status", {})
    return {"today": sess.conv.today, "model": MODEL, "categories": sess.conv.categories,
            "budget": status, "pending": bool(sess.conv.pending), "consented": sess.consented,
            "source": sess.source, "is_demo": sess.source == DEMO_SOURCE,
            "plaid_available": plaid_available()}


@app.post("/api/consent")
async def consent(request: Request, response: Response):
    sess = await _session(request, response)
    sess.consented = bool((await request.json()).get("allow"))
    return {"consented": sess.consented}


@app.get("/api/monthly")
async def monthly(request: Request, response: Response):
    """Spending per budgeted category per month (user's share after splits), for the trend chart:
    the last 6 months. Read via the session's own read-only run_query tool, so it reflects approvals."""
    sess = await _session(request, response)
    conv = sess.conv
    sql = f"""
        SELECT strftime('%Y-%m', s.date) AS month, s.category, ROUND(SUM(s.my_amount), 2) AS spent
        FROM spending s JOIN budgets b ON b.category = s.category
        WHERE s.amount > 0 AND s.date >= date('{conv.today}', 'start of month', '-5 months')
          AND s.date <= '{conv.today}'
        GROUP BY month, s.category ORDER BY month"""  # conv.today is an ISO date from our own DB
    async with sess.lock:
        result = await conv.mcp.call("run_query", {"sql": sql})
        budget_rows = await conv.mcp.call("run_query", {"sql": "SELECT category, monthly_limit FROM budgets"})
    months = sorted({r[0] for r in result["rows"]})
    values = {(m, c): v for m, c, v in result["rows"]}
    return {
        "months": months,
        "partial_month": conv.today[:7] if conv.today[:7] in months else None,  # current month is to-date
        "today": conv.today,
        "series": [{"category": c, "budget": b, "values": [values.get((m, c), 0.0) for m in months]}
                   for c, b in budget_rows["rows"]],
        "categories": [r[0] for r in budget_rows["rows"]],  # fixed order -> fixed colors
    }


@app.post("/api/chat")
async def chat(request: Request, response: Response):
    message = ((await request.json()).get("message") or "").strip()[:2000]
    if not message:
        return JSONResponse({"error": "Empty message"}, status_code=400)
    sess = await _session(request, response)
    if not sess.consented:
        return _needs_consent()
    async with sess.lock:
        events = await agent.send(sess.conv, message)
    return {"events": events}


@app.post("/api/decide")
async def decide(request: Request, response: Response):
    decisions = (await request.json()).get("decisions") or {}
    sess = await _session(request, response)
    if not sess.consented:
        return _needs_consent()
    async with sess.lock:
        events = await agent.decide(sess.conv, decisions)
    return {"events": events}


@app.post("/api/reset")
async def reset(request: Request, response: Response):
    sid = request.cookies.get(COOKIE)
    if sid in sessions:
        await agent.close_conversation(sessions.pop(sid).conv)
    response.delete_cookie(COOKIE)
    return {"ok": True}


# ---------------- Plaid Link (Sandbox only) ----------------

@app.post("/api/plaid/link_token")
async def plaid_link_token(request: Request, response: Response):
    """Step 1: a short-lived token that lets the browser open Plaid's own Link window."""
    sess = await _session(request, response)
    if not sess.consented:
        return _needs_consent()
    if not plaid_available():
        return JSONResponse({"error": "Plaid Sandbox is not configured on this server."}, status_code=503)

    def create():
        from plaid.model.country_code import CountryCode
        from plaid.model.link_token_create_request import LinkTokenCreateRequest
        from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
        from plaid.model.products import Products
        from plaid_client import get_client
        req = LinkTokenCreateRequest(
            client_name="MoneyUp (demo)", language="en", country_codes=[CountryCode("US")],
            user=LinkTokenCreateRequestUser(client_user_id=sess.conv.id),  # a random id, no personal data
            products=[Products("transactions")],
        )
        return get_client().link_token_create(req).link_token

    try:
        return {"link_token": await asyncio.to_thread(create)}
    except Exception as e:  # plaid.ApiException carries a JSON body with the reason
        return JSONResponse({"error": _plaid_error(e)}, status_code=502)


@app.post("/api/plaid/exchange")
async def plaid_exchange(request: Request, response: Response):
    """Step 2: after the visitor approves in Plaid Link, swap the one-time public token for an
    access token, import their (Sandbox) transactions into a fresh private database, and switch
    the session to it. The access token never leaves the server and the agent cannot read it."""
    body = await request.json()
    sess = await _session(request, response)
    if not sess.consented:
        return _needs_consent()
    if not plaid_available():
        return JSONResponse({"error": "Plaid Sandbox is not configured on this server."}, status_code=503)
    institution = (body.get("institution") or "Test bank")[:80]

    def connect_and_import() -> Path:
        import sync
        from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
        from plaid_client import get_client
        client = get_client()
        exchange = client.item_public_token_exchange(
            ItemPublicTokenExchangeRequest(public_token=body["public_token"]))
        path = WORK_DIR / f"plaid_{uuid.uuid4().hex[:12]}.db"
        conn = db.connect(path)  # empty schema + default budgets; today = the real date
        conn.execute("INSERT INTO items (item_id, access_token, institution) VALUES (?, ?, ?)",
                     (exchange.item_id, exchange.access_token, f"{institution} (sandbox)"))
        conn.commit()
        item = conn.execute("SELECT * FROM items").fetchone()
        sync.sync_item(client, conn, item)   # same code path as the daily sync
        ingest.recategorize(conn)
        conn.close()
        return path

    try:
        path = await asyncio.to_thread(connect_and_import)
    except Exception as e:
        return JSONResponse({"error": _plaid_error(e)}, status_code=502)
    async with sess.lock:
        old = sess.conv
        sess.conv = await agent.new_conversation(source_db=path)
        sess.source = f"Plaid Sandbox: {institution}"
        await agent.close_conversation(old)
    return {"ok": True, "source": sess.source}


def _plaid_error(e: Exception) -> str:
    body = getattr(e, "body", None)
    try:
        info = json.loads(body) if body else {}
        return f"Plaid: {info.get('error_code', '')} {info.get('error_message', str(e))}".strip()
    except (TypeError, ValueError):
        return f"Plaid: {e}"
