"""v3/v4: the TA console (FastAPI) plus the Microsoft Graph webhook.

Run locally:   python -m ticket_router serve        then open http://localhost:8000
Run in Docker: docker build -t ticket-router . && docker run -p 8000:8000 ticket-router

Pages:   /  dashboard · /tickets/new · /tickets/{id} · /reviews · /inbox (simulate customer mail) · /audit · /reports
JSON:    /api/team · /api/tickets (POST) · /api/tickets/{id} · /api/tickets/{id}/review (POST)
Graph:   /graph/notifications · /graph/lifecycle (validation handshake + change notifications)
Health:  /healthz
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Optional

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from ..config import DEFAULT_TEAM, PROJECT_ROOT, load_config
from ..graph_api import GraphNotifier, GraphSettings, MailWebhook, MockGraph, apply_calendars, make_client
from ..models import load_team
from ..service import RouterService
from ..store import Store
from ..taxonomy import CATEGORIES, CATEGORY_CODES

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
REPORTS = PROJECT_ROOT / "reports"
basic = HTTPBasic(auto_error=False)


def create_app(service: Optional[RouterService] = None, settings: Optional[GraphSettings] = None, password: Optional[str] = None) -> FastAPI:
    settings = settings or GraphSettings.from_env()
    password = password if password is not None else os.getenv("CONSOLE_PASSWORD", "")
    client = make_client(settings)
    if service is None:
        db = os.getenv("TICKET_ROUTER_DB", str(PROJECT_ROOT / "data" / "runtime" / "ticket_router.db"))
        service = RouterService(load_config(), load_team(DEFAULT_TEAM), store=Store(db),
                                notifier=GraphNotifier(client, settings, PROJECT_ROOT / "outbox"), notifier_mode=f"graph-{settings.mode}")
    svc = service
    hook = MailWebhook(svc, client, settings)
    if isinstance(client, MockGraph):  # the fake tenant delivers notifications straight to our handler
        client.create_subscription(f"users/{settings.support_mailbox}/mailFolders('inbox')/messages",
                                   f"{settings.public_base_url}/graph/notifications", f"{settings.public_base_url}/graph/lifecycle",
                                   settings.client_state, 4000)
        client.webhook = hook.process

    app = FastAPI(title="Ticket Router", version="0.4.0")
    app.state.service, app.state.client, app.state.settings = svc, client, settings

    def auth(creds: Optional[HTTPBasicCredentials] = Depends(basic)) -> str:
        if not password:
            return "TA"
        if creds is None or not secrets.compare_digest(creds.password, password):
            raise HTTPException(401, "login required", headers={"WWW-Authenticate": "Basic"})
        return creds.username or "TA"

    def page(request: Request, name: str, **ctx) -> HTMLResponse:
        base = {"mode": settings.mode, "pending": len(svc.pending_reviews()), "agent_ready": _agent_ready(svc),
                "categories": CATEGORIES, "category_codes": CATEGORY_CODES, "engineers": svc.team}
        return TEMPLATES.TemplateResponse(request, name, {**base, **ctx})

    # ------------------------------------------------------------------ console
    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True, "graph_mode": settings.mode}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request, user: str = Depends(auth)):
        return page(request, "dashboard.html", team=svc.team_snapshot(), tickets=svc.store.tickets(limit=15))

    @app.get("/tickets/new", response_class=HTMLResponse)
    def new_ticket(request: Request, user: str = Depends(auth)):
        return page(request, "new_ticket.html")

    @app.post("/tickets/new")
    def create_ticket(title: str = Form(...), body: str = Form(...), severity: str = Form("B"), customer_id: str = Form("C100"),
                      user: str = Depends(auth)):
        v = svc.submit(title, body, severity=severity, customer_id=customer_id.strip() or "C100", source="console", actor=user)
        return RedirectResponse(f"/tickets/{v['id']}", status_code=303)

    @app.get("/tickets/{ticket_id}", response_class=HTMLResponse)
    def ticket_page(request: Request, ticket_id: str, user: str = Depends(auth), msg: str = ""):
        try:
            v = svc.ticket_view(ticket_id)
        except ValueError:
            raise HTTPException(404, "ticket not found")
        names = {e.id: e.name for e in svc.team}
        return page(request, "ticket.html", t=v, names=names, msg=msg,
                    agent_waiting=bool(svc.agent and svc.agent.pending(ticket_id)))

    @app.post("/tickets/{ticket_id}/review")
    def review(ticket_id: str, action: str = Form(...), engineer_id: str = Form(""), note: str = Form(""), user: str = Depends(auth)):
        try:
            if svc.agent and svc.agent.pending(ticket_id):
                svc.agent.resume(ticket_id, action, engineer_id or None, actor=user, note=note)
            else:
                svc.review(ticket_id, action, engineer_id or None, actor=user, note=note)
            msg = "saved"
        except ValueError as e:
            msg = str(e)
        return RedirectResponse(f"/tickets/{ticket_id}?msg={msg}", status_code=303)

    @app.post("/tickets/{ticket_id}/agent")
    def ask_agent(ticket_id: str, user: str = Depends(auth)):
        if not _agent_ready(svc):
            return RedirectResponse(f"/tickets/{ticket_id}?msg=The agent needs ANTHROPIC_API_KEY in .env", status_code=303)
        _get_agent(svc).investigate(ticket_id)
        return RedirectResponse(f"/tickets/{ticket_id}?msg=agent proposal ready", status_code=303)

    @app.get("/reviews", response_class=HTMLResponse)
    def reviews(request: Request, user: str = Depends(auth)):
        rows = [{**r, "why": (svc.store.decisions(r["id"]) or [{}])[-1].get("note")} for r in svc.pending_reviews()]
        return page(request, "reviews.html", rows=rows)

    @app.get("/audit", response_class=HTMLResponse)
    def audit(request: Request, user: str = Depends(auth)):
        return page(request, "audit.html", rows=svc.store.audit_log(300))

    @app.get("/inbox", response_class=HTMLResponse)
    def inbox(request: Request, user: str = Depends(auth), msg: str = ""):
        sent = client.sent[-10:][::-1] if isinstance(client, MockGraph) else []
        return page(request, "inbox.html", msg=msg, sent=sent)

    @app.post("/inbox")
    def inbox_send(sender: str = Form(...), subject: str = Form(...), body: str = Form(...), user: str = Depends(auth)):
        if not isinstance(client, MockGraph):
            raise HTTPException(400, "the inbox simulator only works with GRAPH_MODE=mock")
        client.receive_email(sender, subject, body)
        last = svc.store.tickets(limit=1)
        return RedirectResponse(f"/tickets/{last[0]['id']}" if last else "/inbox", status_code=303)

    @app.post("/calendars/check")
    def check_calendars(user: str = Depends(auth)):
        summary = apply_calendars(svc, client, settings)
        return RedirectResponse(f"/inbox?msg=calendars: {', '.join(f'{k}={v}' for k, v in sorted(summary.items()))}", status_code=303)

    @app.get("/reports", response_class=HTMLResponse)
    def reports(request: Request, user: str = Depends(auth)):
        files = sorted(p.name for p in REPORTS.glob("*.md"))
        return page(request, "reports.html", files=files)

    @app.get("/reports/{name}")
    def report_file(name: str, user: str = Depends(auth)):
        path = (REPORTS / name).resolve()
        if REPORTS.resolve() not in path.parents or not path.is_file():
            raise HTTPException(404)
        return PlainTextResponse(path.read_text(encoding="utf-8"), media_type="text/markdown; charset=utf-8")

    # ------------------------------------------------------------------ JSON API
    @app.get("/api/team")
    def api_team(user: str = Depends(auth)):
        return svc.team_snapshot()

    @app.post("/api/tickets")
    def api_create(payload: dict, user: str = Depends(auth)):
        try:
            return svc.submit(payload["title"], payload["body"], severity=payload.get("severity", "B"),
                              customer_id=payload.get("customer_id", "C100"), source="api", actor=user)
        except KeyError as e:
            raise HTTPException(422, f"missing field {e}")

    @app.get("/api/tickets/{ticket_id}")
    def api_ticket(ticket_id: str, user: str = Depends(auth)):
        try:
            return svc.ticket_view(ticket_id)
        except ValueError:
            raise HTTPException(404, "ticket not found")

    @app.post("/api/tickets/{ticket_id}/review")
    def api_review(ticket_id: str, payload: dict, user: str = Depends(auth)):
        try:
            return svc.review(ticket_id, payload["action"], payload.get("engineer_id"), actor=user, note=payload.get("note", ""))
        except (KeyError, ValueError) as e:
            raise HTTPException(422, str(e))

    # ------------------------------------------------------------------ Microsoft Graph
    @app.post("/graph/notifications")
    async def graph_notifications(request: Request, background: BackgroundTasks):
        token = request.query_params.get("validationToken")
        if token is not None:  # subscription handshake: echo the token as plain text within 10 seconds
            return PlainTextResponse(token, status_code=200)
        payload = await request.json()
        background.add_task(hook.process, payload)  # answer 202 at once; Graph retries slow endpoints
        return Response(status_code=202)

    @app.post("/graph/lifecycle")
    async def graph_lifecycle(request: Request):
        token = request.query_params.get("validationToken")
        if token is not None:
            return PlainTextResponse(token, status_code=200)
        payload = await request.json()
        for item in payload.get("value", []):
            svc.store.audit("graph", f"lifecycle:{item.get('lifecycleEvent')}", None, str(item.get("subscriptionId")))
        return Response(status_code=202)

    return app


def _agent_ready(svc: RouterService) -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY")) or svc.agent is not None


def _get_agent(svc: RouterService):
    if svc.agent is None:
        from ..agent import ExceptionAgent

        ExceptionAgent(svc)
    return svc.agent


def app_from_env() -> FastAPI:
    """Entry point for uvicorn: `uvicorn ticket_router.web.app:app_from_env --factory`."""
    try:
        from dotenv import load_dotenv

        load_dotenv(PROJECT_ROOT / ".env")
    except ImportError:
        pass
    return create_app()
