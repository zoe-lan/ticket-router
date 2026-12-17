"""v4 Microsoft Graph layer: request shapes, throttling, webhook validation, idempotency, calendars."""

import json

import httpx
import pytest

from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.graph_api import (GraphNotifier, GraphSettings, HttpGraphClient, MailWebhook, MockGraph,
                                     apply_calendars, message_to_ticket_fields, read_availability)
from ticket_router.models import load_team
from ticket_router.service import RouterService
from ticket_router.understanding.keyword import KeywordClassifier


def http_client(handler):
    return HttpGraphClient(GraphSettings(mode="live"), http=httpx.Client(transport=httpx.MockTransport(handler)), token_provider=lambda: "tok")


def test_send_mail_and_get_schedule_request_shapes():
    seen = []

    def handler(req):
        seen.append((req.method, req.url.path, json.loads(req.content or b"null"), req.headers["Authorization"]))
        if req.url.path.endswith("getSchedule"):
            return httpx.Response(200, json={"value": [{"scheduleId": "a@example.com", "availabilityView": "0022"}]})
        return httpx.Response(202)

    c = http_client(handler)
    c.send_mail("router@example.com", "a@example.com", "Hi", "Body", cc="ta@example.com")
    from datetime import datetime
    out = c.get_schedule("router@example.com", ["a@example.com"], datetime(2026, 12, 17, 9), datetime(2026, 12, 17, 10), 15)
    (m1, p1, b1, auth), (m2, p2, b2, _) = seen
    assert (m1, p1) == ("POST", "/v1.0/users/router@example.com/sendMail") and auth == "Bearer tok"
    assert b1["message"]["toRecipients"][0]["emailAddress"]["address"] == "a@example.com"
    assert b1["message"]["ccRecipients"][0]["emailAddress"]["address"] == "ta@example.com"
    assert p2 == "/v1.0/users/router@example.com/calendar/getSchedule"
    assert b2["schedules"] == ["a@example.com"] and b2["availabilityViewInterval"] == 15
    assert out[0]["availabilityView"] == "0022"


def test_throttling_is_retried_with_retry_after(monkeypatch):
    calls = []
    monkeypatch.setattr("time.sleep", lambda s: calls.append(("sleep", s)))

    def handler(req):
        calls.append("req")
        return httpx.Response(429, headers={"Retry-After": "1"}) if calls.count("req") == 1 else httpx.Response(202)

    http_client(handler).send_mail("r@example.com", "a@example.com", "s", "b")
    assert calls == ["req", ("sleep", 1.0), "req"]


def test_availability_codes():
    assert read_availability("0003", 50, 15) == ("oof", float("inf"))
    assert read_availability("0222000", 20, 15) == ("busy", 40.0)  # busy until minute 60
    assert read_availability("0000", 10, 15) == ("free", 0.0)


def test_message_to_ticket_fields():
    f = message_to_ticket_fields({"subject": "[Sev A] Whole office offline", "body": {"contentType": "html", "content": "<p>VPN <b>down</b></p>"},
                                  "from": {"emailAddress": {"address": "c017@customer.example"}}})
    assert f == {"title": "Whole office offline", "body": "VPN down", "severity": "A", "customer_id": "C017"}


@pytest.fixture
def setup(tmp_path):
    settings = GraphSettings(mode="mock", client_state="s3cret")
    mock = MockGraph(settings)
    svc = RouterService(load_config(), load_team(DEFAULT_TEAM), classifier=KeywordClassifier(),
                        notifier=GraphNotifier(mock, settings, tmp_path), notifier_mode="graph-mock")
    hook = MailWebhook(svc, mock, settings)
    mock.create_subscription("users/support@example.com/mailFolders('inbox')/messages", "https://x/graph/notifications",
                             "https://x/graph/lifecycle", "s3cret", 4000)
    return mock, svc, hook


def test_end_to_end_mail_in_mail_out_and_duplicates(setup):
    mock, svc, hook = setup
    payload = mock.receive_email("c017@customer.example", "VPN keeps disconnecting", "Every five minutes since this morning.")
    first = hook.process(payload)
    assert first[0]["status"] == "assigned" and first[0]["assignee"]
    assert mock.sent and mock.sent[0]["to"] == svc.state.engineers[first[0]["assignee"]].email
    again = hook.process(payload)  # Graph may deliver the same notification twice
    assert again[0]["status"] == "duplicate" and len(mock.sent) == 1


def test_wrong_client_state_is_rejected(setup):
    mock, svc, hook = setup
    payload = mock.receive_email("c017@customer.example", "x", "y")
    payload["value"][0]["clientState"] = "forged"
    assert hook.process(payload)[0]["status"] == "rejected"


def test_calendars_mark_oof_and_meetings(setup):
    mock, svc, hook = setup
    mock.calendars = {"kevin.wang@example.com": "3" * 32, "lina.zhou@example.com": "0" * 8 + "2222" + "0" * 20}
    summary = apply_calendars(svc, mock, mock.settings)
    assert summary["e02"] == "oof" and not svc.state.is_available("e02", svc.now)
    assert summary["e01"] == "busy" and svc.state.projected_wait("e01", "C", svc.now) >= 60
