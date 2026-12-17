"""The TA console and the Graph webhook, through FastAPI's test client."""

import pytest
from fastapi.testclient import TestClient

from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.graph_api import GraphNotifier, GraphSettings, MockGraph
from ticket_router.models import load_team
from ticket_router.service import RouterService
from ticket_router.understanding.keyword import KeywordClassifier
from ticket_router.web.app import create_app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings = GraphSettings(mode="mock", client_state="s3cret")
    svc = RouterService(load_config(), load_team(DEFAULT_TEAM), classifier=KeywordClassifier(),
                        notifier=GraphNotifier(MockGraph(settings), settings, tmp_path))
    return TestClient(create_app(svc, settings, password=""))


def test_pages_render(client):
    for path in ["/", "/tickets/new", "/reviews", "/audit", "/inbox", "/reports", "/healthz"]:
        assert client.get(path).status_code == 200, path


def test_create_ticket_and_view_it(client):
    r = client.post("/tickets/new", data={"title": "VPN keeps disconnecting", "body": "Every 5 minutes.", "severity": "B", "customer_id": "C017"},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get(r.headers["location"])
    assert "Candidates" in page.text and "assigned" in page.text


def test_review_flow(client):
    r = client.post("/api/tickets", json={"title": "Something is off", "body": "It just does not work."})
    tid = r.json()["id"]
    assert r.json()["status"] == "pending_review"
    assert "Your decision" in client.get(f"/tickets/{tid}").text
    client.post(f"/tickets/{tid}/review", data={"action": "override", "engineer_id": "e04", "note": "checked"})
    assert client.get(f"/api/tickets/{tid}").json()["assignee"] == "e04"


def test_graph_validation_handshake_and_notifications(client):
    r = client.post("/graph/notifications?validationToken=abc%20123")
    assert r.status_code == 200 and r.text == "abc 123" and r.headers["content-type"].startswith("text/plain")
    bad = client.post("/graph/notifications", json={"value": [{"clientState": "forged", "resourceData": {"id": "x"}}]})
    assert bad.status_code == 202


def test_inbox_simulator_routes_mail(client):
    r = client.post("/inbox", data={"sender": "c003@customer.example", "subject": "[Sev A] Whole office cannot connect to the VPN",
                                    "body": "Connection timeout for everyone since 9:00."}, follow_redirects=False)
    assert r.status_code == 303 and "/tickets/" in r.headers["location"]
    assert "Sev A" in client.get(r.headers["location"]).text


def test_password_protects_the_console(tmp_path):
    settings = GraphSettings(mode="mock")
    svc = RouterService(load_config(), load_team(DEFAULT_TEAM), classifier=KeywordClassifier(),
                        notifier=GraphNotifier(MockGraph(settings), settings, tmp_path))
    c = TestClient(create_app(svc, settings, password="pw"))
    assert c.get("/").status_code == 401
    assert c.get("/", auth=("ta", "pw")).status_code == 200
    assert c.get("/healthz").status_code == 200  # health check stays open for the hosting platform
    assert c.post("/graph/notifications?validationToken=t").status_code == 200  # Graph cannot log in
