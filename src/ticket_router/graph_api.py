"""v4: Microsoft Graph integration (mail in, calendar check, mail out).

Three modes, chosen with GRAPH_MODE:
  mock   - a fake in-memory Microsoft 365 tenant. No account needed. Default.
  dryrun - real Graph for READING (mail, calendars); emails are written to outbox/ instead of sent.
  live   - real Graph for reading AND sending.

The real flow (docs/graph-and-deployment.md explains each step):
  1. We create a SUBSCRIPTION on the shared support mailbox's Inbox (POST /subscriptions).
     Graph first calls our notificationUrl with ?validationToken=...; we must echo it back
     as text/plain within 10 seconds, or the subscription is not created.
  2. When a mail arrives, Graph POSTs {"value": [...]} to our webhook. Each item carries
     clientState (a shared secret we check) and resourceData.id (the message id).
     We answer 202 at once and process in the background; the same notification can
     arrive twice, so we keep a list of processed message ids (idempotency).
  3. We fetch the message (GET /users/{mailbox}/messages/{id}), turn it into a ticket, route it.
  4. Before routing we ask the calendars (POST /users/{x}/calendar/getSchedule): who is out of
     office or in a meeting right now.
  5. We send the "why you" email (POST /users/{sender}/sendMail).
  6. Mail subscriptions expire after a few days: renew them (PATCH /subscriptions/{id}) on a schedule.

Least-privilege application permissions: Mail.Read (support mailbox), Mail.Send (sender mailbox),
Calendars.ReadBasic. Restrict the app to those two mailboxes with Exchange Online RBAC for Applications.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Protocol

from .notify import EmailMessage, OutboxNotifier

GRAPH = "https://graph.microsoft.com/v1.0"


@dataclass
class GraphSettings:
    mode: str = "mock"  # mock | dryrun | live
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = ""
    support_mailbox: str = "support@example.com"  # where customers write
    sender: str = "ticket-router@example.com"  # the mailbox notifications are sent from
    client_state: str = "change-me"  # shared secret echoed in every notification
    public_base_url: str = "http://localhost:8000"
    time_zone: str = "Singapore Standard Time"

    @classmethod
    def from_env(cls) -> "GraphSettings":
        g = os.getenv
        return cls(
            mode=(g("GRAPH_MODE") or "mock").lower(), tenant_id=g("GRAPH_TENANT_ID", ""), client_id=g("GRAPH_CLIENT_ID", ""),
            client_secret=g("GRAPH_CLIENT_SECRET", ""), support_mailbox=g("GRAPH_SUPPORT_MAILBOX", "support@example.com"),
            sender=g("GRAPH_SENDER", "ticket-router@example.com"), client_state=g("GRAPH_CLIENT_STATE", "change-me"),
            public_base_url=g("PUBLIC_BASE_URL", "http://localhost:8000"), time_zone=g("GRAPH_TIME_ZONE", "Singapore Standard Time"),
        )


class GraphClient(Protocol):
    def get_message(self, mailbox: str, message_id: str) -> dict: ...
    def send_mail(self, sender: str, to: str, subject: str, body: str, cc: Optional[str] = None) -> None: ...
    def get_schedule(self, requester: str, emails: list[str], start: datetime, end: datetime, interval: int = 15) -> list[dict]: ...
    def create_subscription(self, resource: str, notification_url: str, lifecycle_url: str, client_state: str, minutes: int) -> dict: ...
    def renew_subscription(self, subscription_id: str, minutes: int) -> dict: ...


# =============================================================================== real Graph
class HttpGraphClient:
    """Talks to graph.microsoft.com with an app-only token (client credentials flow via MSAL)."""

    def __init__(self, settings: GraphSettings, http: Any = None, token_provider: Optional[Callable[[], str]] = None) -> None:
        import httpx

        self.s = settings
        self.http = http or httpx.Client(timeout=20)
        self._token_provider = token_provider
        self._token: Optional[tuple[str, float]] = None

    def _token_value(self) -> str:
        if self._token_provider:
            return self._token_provider()
        if self._token and self._token[1] > time.time() + 60:
            return self._token[0]
        import msal

        app = msal.ConfidentialClientApplication(
            self.s.client_id, authority=f"https://login.microsoftonline.com/{self.s.tenant_id}", client_credential=self.s.client_secret,
        )
        res = app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
        if "access_token" not in res:
            raise RuntimeError(f"token request failed: {res.get('error')}: {res.get('error_description')}")
        self._token = (res["access_token"], time.time() + int(res.get("expires_in", 3600)))
        return self._token[0]

    def _request(self, method: str, path: str, json: Any = None, retries: int = 4) -> Any:
        """Honours 429/503 Retry-After (Graph throttling) with a capped exponential fallback."""
        for attempt in range(retries + 1):
            r = self.http.request(method, f"{GRAPH}{path}", json=json,
                                  headers={"Authorization": f"Bearer {self._token_value()}", "Content-Type": "application/json"})
            if r.status_code in (429, 503, 504) and attempt < retries:
                wait = float(r.headers.get("Retry-After", 2 ** attempt))
                time.sleep(min(wait, 30))
                continue
            r.raise_for_status()
            return r.json() if r.content else None
        raise RuntimeError("unreachable")

    def get_message(self, mailbox: str, message_id: str) -> dict:
        return self._request("GET", f"/users/{mailbox}/messages/{message_id}?$select=id,subject,body,from,receivedDateTime")

    def send_mail(self, sender: str, to: str, subject: str, body: str, cc: Optional[str] = None) -> None:
        msg: dict[str, Any] = {"subject": subject, "body": {"contentType": "Text", "content": body},
                               "toRecipients": [{"emailAddress": {"address": to}}]}
        if cc:
            msg["ccRecipients"] = [{"emailAddress": {"address": cc}}]
        self._request("POST", f"/users/{sender}/sendMail", json={"message": msg, "saveToSentItems": True})

    def get_schedule(self, requester: str, emails: list[str], start: datetime, end: datetime, interval: int = 15) -> list[dict]:
        tz = self.s.time_zone
        body = {"schedules": emails, "startTime": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": tz},
                "endTime": {"dateTime": end.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": tz}, "availabilityViewInterval": interval}
        return self._request("POST", f"/users/{requester}/calendar/getSchedule", json=body)["value"]

    def create_subscription(self, resource: str, notification_url: str, lifecycle_url: str, client_state: str, minutes: int) -> dict:
        exp = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self._request("POST", "/subscriptions", json={
            "changeType": "created", "notificationUrl": notification_url, "lifecycleNotificationUrl": lifecycle_url,
            "resource": resource, "expirationDateTime": exp, "clientState": client_state})

    def renew_subscription(self, subscription_id: str, minutes: int) -> dict:
        exp = (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self._request("PATCH", f"/subscriptions/{subscription_id}", json={"expirationDateTime": exp})


# =============================================================================== mock tenant
@dataclass
class MockGraph:
    """An in-memory stand-in for a Microsoft 365 tenant with the same method shapes as HttpGraphClient."""

    settings: GraphSettings = field(default_factory=GraphSettings)
    messages: dict[str, dict] = field(default_factory=dict)
    sent: list[dict] = field(default_factory=list)
    subscriptions: dict[str, dict] = field(default_factory=dict)
    calendars: dict[str, str] = field(default_factory=dict)  # email -> availabilityView string for today
    webhook: Optional[Callable[[dict], Any]] = None  # where the mock "Graph" POSTs notifications

    def receive_email(self, sender: str, subject: str, body: str) -> dict:
        """A customer writes to the support mailbox. Like Graph, we notify every matching subscription."""
        mid = "AAMk" + uuid.uuid4().hex[:20]
        self.messages[mid] = {"id": mid, "subject": subject, "body": {"contentType": "Text", "content": body},
                              "from": {"emailAddress": {"address": sender}},
                              "receivedDateTime": datetime.now(timezone.utc).isoformat()}
        payload = {"value": [{"subscriptionId": sid, "clientState": sub["clientState"], "changeType": "created",
                              "resource": f"Users/{self.settings.support_mailbox}/Messages/{mid}",
                              "resourceData": {"@odata.type": "#Microsoft.Graph.Message", "id": mid}}
                             for sid, sub in self.subscriptions.items()]}
        if self.webhook and payload["value"]:
            self.webhook(payload)
        return payload

    def get_message(self, mailbox: str, message_id: str) -> dict:
        return self.messages[message_id]

    def send_mail(self, sender: str, to: str, subject: str, body: str, cc: Optional[str] = None) -> None:
        self.sent.append({"from": sender, "to": to, "cc": cc, "subject": subject, "body": body})

    def get_schedule(self, requester: str, emails: list[str], start: datetime, end: datetime, interval: int = 15) -> list[dict]:
        slots = int((end - start).total_seconds() // 60 // interval)
        return [{"scheduleId": e, "availabilityView": (self.calendars.get(e) or "0" * slots)[:slots].ljust(slots, "0")} for e in emails]

    def create_subscription(self, resource: str, notification_url: str, lifecycle_url: str, client_state: str, minutes: int) -> dict:
        sid = str(uuid.uuid4())
        self.subscriptions[sid] = {"id": sid, "resource": resource, "clientState": client_state, "notificationUrl": notification_url}
        return self.subscriptions[sid]

    def renew_subscription(self, subscription_id: str, minutes: int) -> dict:
        return self.subscriptions[subscription_id]


# =============================================================================== helpers
def read_availability(view: str, minute_of_day: float, interval: int = 15) -> tuple[str, float]:
    """From getSchedule's availabilityView (0 free, 1 tentative, 2 busy, 3 out of office)
    return (status now, minutes until free). The view starts at the beginning of the working day."""
    i = int(minute_of_day // interval)
    if i >= len(view):
        return "free", 0.0
    code = view[i]
    if code == "3":
        return "oof", float("inf")
    if code == "2":
        j = i
        while j < len(view) and view[j] == "2":
            j += 1
        return "busy", (j * interval) - minute_of_day
    return "free", 0.0


def apply_calendars(service, client: GraphClient, settings: GraphSettings, day_start: Optional[datetime] = None, interval: int = 15) -> dict:
    """Ask Graph who is out of office or in a meeting right now, and tell the team state."""
    from .taxonomy import MINUTES_PER_DAY, day_of

    start = day_start or datetime.now().replace(hour=9, minute=0, second=0, microsecond=0)
    end = start + timedelta(minutes=MINUTES_PER_DAY)
    emails = {e.email: e.id for e in service.team}
    minute = service.now % MINUTES_PER_DAY
    summary = {}
    for item in client.get_schedule(settings.sender, list(emails), start, end, interval):
        e_id = emails.get(item["scheduleId"])
        if not e_id:
            continue
        status, minutes = read_availability(item.get("availabilityView", ""), minute, interval)
        if status == "oof":
            service.state.oof_days[e_id].add(day_of(service.now))
        elif status == "busy":
            service.state.meeting_until[e_id] = service.now + minutes
        summary[e_id] = status
    service.store.audit("graph", "calendars_checked", None, ", ".join(f"{k}={v}" for k, v in sorted(summary.items())))
    return summary


SEV_TAG = re.compile(r"\[\s*sev\s*([abc])\s*\]", re.I)
HTML_TAG = re.compile(r"<[^>]+>")


def message_to_ticket_fields(msg: dict) -> dict:
    """Turn a Graph message into ticket fields. Severity from a [Sev A] tag in the subject (default B);
    customer id from the sender (c017@... -> C017, otherwise the sender's domain)."""
    subject = msg.get("subject") or "(no subject)"
    body = msg.get("body", {}).get("content", "")
    if msg.get("body", {}).get("contentType", "").lower() == "html":
        body = HTML_TAG.sub(" ", body)
    sender = msg.get("from", {}).get("emailAddress", {}).get("address", "unknown@unknown")
    m = SEV_TAG.search(subject)
    local, _, domain = sender.partition("@")
    cid = local.upper() if re.fullmatch(r"c\d{3}", local, re.I) else domain.split(".")[0][:12].upper() or "UNKNOWN"
    return {"title": SEV_TAG.sub("", subject).strip(), "body": " ".join(body.split())[:4000],
            "severity": m.group(1).upper() if m else "B", "customer_id": cid}


class GraphNotifier:
    """Notifier that sends through Graph (live) or writes to outbox/ (mock and dryrun)."""

    def __init__(self, client: GraphClient, settings: GraphSettings, outbox: Any) -> None:
        self.client, self.s = client, settings
        self.outbox = OutboxNotifier(outbox)

    def send(self, message: EmailMessage, ticket_id: str, engineer_id: str) -> Optional[str]:
        if self.s.mode == "dryrun":
            return self.outbox.send(message, ticket_id, engineer_id)
        self.client.send_mail(self.s.sender, message.to_address, message.subject, message.body, message.cc)
        self.outbox.send(message, ticket_id, engineer_id)  # keep a local copy for the console
        return None


class MailWebhook:
    """Handles Graph change notifications for the support mailbox."""

    def __init__(self, service, client: GraphClient, settings: GraphSettings) -> None:
        self.service, self.client, self.s = service, client, settings

    def process(self, payload: dict) -> list[dict]:
        results = []
        for item in payload.get("value", []):
            if item.get("clientState") != self.s.client_state:
                self.service.store.audit("graph", "rejected_notification", None, "clientState mismatch")
                results.append({"status": "rejected", "reason": "clientState mismatch"})
                continue
            mid = (item.get("resourceData") or {}).get("id")
            if not mid or not self.service.store.mark_processed(mid, ""):
                results.append({"status": "duplicate", "message_id": mid})
                continue
            fields = message_to_ticket_fields(self.client.get_message(self.s.support_mailbox, mid))
            view = self.service.submit(**fields, source="graph", actor="graph")
            results.append({"status": view["status"], "ticket_id": view["id"], "assignee": view["assignee"], "message_id": mid})
        return results


def make_client(settings: GraphSettings) -> GraphClient:
    return MockGraph(settings) if settings.mode == "mock" else HttpGraphClient(settings)
