"""v3: an MCP server, so any MCP client (an IDE assistant such as Cursor, or a desktop chat app) can use the router.

MCP (Model Context Protocol) is a standard way to give an AI assistant tools. Here a TA
can ask in plain language: "who is free for a Sev A network ticket?", "why did T-1003
go to Sophie?", "approve the recommendation for T-1005". Every tool calls the same
RouterService as the web console, so the audit trail is shared.

Run:  python -m ticket_router mcp      (stdio transport; see docs/exception-agent.md for the client config)
"""

from __future__ import annotations

import json
import os
from typing import Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .config import DEFAULT_TEAM, PROJECT_ROOT, load_config
from .models import load_team
from .service import RouterService
from .store import Store

INSTRUCTIONS = (
    "Tools for a technical-support ticket router. Reading tools are safe. submit_ticket creates a ticket and may "
    "assign it; review_ticket changes who owns a ticket, so confirm with the user before calling it."
)


def build_server(service: Optional[RouterService] = None) -> MCPServer:
    if service is None:
        db = os.getenv("TICKET_ROUTER_DB", str(PROJECT_ROOT / "data" / "runtime" / "ticket_router.db"))
        service = RouterService(load_config(), load_team(DEFAULT_TEAM), store=Store(db))
    svc = service
    server = MCPServer("ticket-router", instructions=INSTRUCTIONS)
    read_only = ToolAnnotations(read_only_hint=True, open_world_hint=False)
    writes = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    @server.tool(annotations=read_only)
    def team_status() -> str:
        """Who is on duty, how busy everyone is, how long a new Sev B ticket would wait for each person, and their skills."""
        return json.dumps(svc.team_snapshot(), ensure_ascii=False)

    @server.tool(annotations=writes)
    def submit_ticket(title: str, body: str, severity: str = "B", customer_id: str = "C100") -> str:
        """Create a ticket and route it. Confident decisions are assigned and an email is sent;
        risky ones are flagged for TA review. Returns the decision with its explanation."""
        v = svc.submit(title, body, severity=severity, customer_id=customer_id, source="mcp", actor="mcp")
        d = v["decisions"][-1]
        return json.dumps({"ticket_id": v["id"], "status": v["status"], "assignee": v["assignee"], "category": v["category"],
                           "explanation": d["detail"]["explanation"], "flagged_because": d["note"]}, ensure_ascii=False)

    @server.tool(annotations=read_only)
    def explain_ticket(ticket_id: str) -> str:
        """Why a ticket went (or would go) to a person: the cost breakdown, the runner-up, who was excluded and why."""
        v = svc.ticket_view(ticket_id)
        d = v["decisions"][-1] if v["decisions"] else {}
        return json.dumps({"ticket_id": ticket_id, "status": v["status"], "assignee": v["assignee"],
                           "explanation": d.get("detail", {}).get("explanation"), "excluded": d.get("detail", {}).get("excluded"),
                           "reviews": v["reviews"]}, ensure_ascii=False, default=str)

    @server.tool(annotations=read_only)
    def similar_tickets(text: str, k: int = 5) -> str:
        """Past solved tickets similar to the text, and who solved them."""
        return json.dumps(svc.similar_tickets(text, min(max(k, 1), 10)), ensure_ascii=False)

    @server.tool(annotations=read_only)
    def pending_reviews() -> str:
        """Tickets waiting for a human decision, with the reason they were flagged."""
        rows = svc.pending_reviews()
        return json.dumps([{"ticket_id": r["id"], "title": r["title"], "severity": r["severity"], "category": r["category"],
                            "flagged_because": (svc.store.decisions(r["id"]) or [{}])[-1].get("note")} for r in rows], ensure_ascii=False)

    @server.tool(annotations=writes)
    def review_ticket(ticket_id: str, action: str, engineer_id: str = "", note: str = "") -> str:
        """Human decision on a flagged ticket. action: approve (take the recommendation), override (needs engineer_id),
        or reject (handle manually). Changes ticket ownership: confirm with the user first."""
        v = svc.review(ticket_id, action, engineer_id or None, actor="TA via MCP", note=note)
        return json.dumps({"ticket_id": ticket_id, "status": v["status"], "assignee": v["assignee"]}, ensure_ascii=False)

    return server


def main() -> None:
    build_server().run("stdio")


if __name__ == "__main__":
    main()
