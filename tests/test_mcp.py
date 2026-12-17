"""The MCP server, exercised through a real MCP client session in memory."""

import json

import anyio
import pytest
from mcp import Client

from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.mcp_server import build_server
from ticket_router.models import load_team
from ticket_router.notify import OutboxNotifier
from ticket_router.service import RouterService
from ticket_router.understanding.keyword import KeywordClassifier


@pytest.fixture
def server(tmp_path):
    svc = RouterService(load_config(), load_team(DEFAULT_TEAM), classifier=KeywordClassifier(), notifier=OutboxNotifier(tmp_path))
    return build_server(svc), svc


def text_of(result):
    return result.content[0].text


def test_tools_are_listed_with_safety_hints(server):
    srv, _ = server

    async def go():
        async with Client(srv) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert {"team_status", "submit_ticket", "explain_ticket", "similar_tickets", "pending_reviews", "review_ticket"} <= set(tools)
            assert tools["team_status"].annotations.read_only_hint is True
            assert tools["review_ticket"].annotations.read_only_hint is False

    anyio.run(go)


def test_submit_then_explain_then_review(server):
    srv, svc = server

    async def go():
        async with Client(srv) as c:
            r = json.loads(text_of(await c.call_tool("submit_ticket", {"title": "VPN keeps disconnecting", "body": "Every 5 minutes.", "severity": "B"})))
            assert r["category"] == "network_connectivity"
            ex = json.loads(text_of(await c.call_tool("explain_ticket", {"ticket_id": r["ticket_id"]})))
            assert ex["explanation"]
            r2 = json.loads(text_of(await c.call_tool("submit_ticket", {"title": "Something is off", "body": "It just doesn't work."})))
            assert r2["status"] == "pending_review"  # keyword rules found no category
            pend = json.loads(text_of(await c.call_tool("pending_reviews", {})))
            assert any(p["ticket_id"] == r2["ticket_id"] for p in pend)
            done = json.loads(text_of(await c.call_tool("review_ticket", {"ticket_id": r2["ticket_id"], "action": "override", "engineer_id": "e04"})))
            assert done["assignee"] == "e04"

    anyio.run(go)
