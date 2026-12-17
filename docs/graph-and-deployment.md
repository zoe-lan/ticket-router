# Microsoft Graph integration and deployment (v4)

Code: `src/ticket_router/graph_api.py`, `src/ticket_router/web/app.py`. By default everything runs against a **mock Microsoft 365 tenant**, so the full flow works without any account. Switching to a real tenant is configuration only.

## 1. End-to-end flow

```mermaid
sequenceDiagram
    autonumber
    participant C as Customer
    participant MB as Support mailbox<br/>(Exchange Online)
    participant G as Microsoft Graph
    participant W as /graph/notifications
    participant R as RouterService
    participant E as Engineer

    Note over W,G: once: create the subscription
    W->>G: POST /subscriptions (resource: support mailbox inbox)
    G->>W: POST ?validationToken=...
    W-->>G: 200 text/plain, token echoed (within 10 s)
    G-->>W: subscription created (expires; must be renewed)

    C->>MB: email
    G->>W: POST notification {value:[{clientState, resourceData.id}]}
    W-->>G: 202 at once; processing continues in the background
    W->>W: check clientState; de-duplicate by message ID
    W->>G: GET /users/{support mailbox}/messages/{id}
    W->>G: POST /users/{x}/calendar/getSchedule (leave and meetings)
    W->>R: convert to a ticket and route (v3 engine)
    R->>G: POST /users/{sender}/sendMail ("why you" email)
    G->>E: email
```

## 2. The details that matter

| Step | What to get right | Where |
|---|---|---|
| Subscribe | resource = messages in the support inbox; `clientState` = your own random secret | `HttpGraphClient.create_subscription`, `graph-subscribe` command |
| Validation handshake | Graph first calls the URL with `validationToken`; echo it as plain text within 10 seconds or the subscription fails | `/graph/notifications` in `web/app.py` |
| Notifications | return 202 first, process in the background; slow responses make Graph retry | FastAPI `BackgroundTasks` |
| Authenticity | reject notifications whose `clientState` does not match | `MailWebhook.process` |
| Idempotency | the same message can be notified twice; process each message ID once | `Store.mark_processed` (unique key) |
| Read the message | request only needed fields (`$select`); strip HTML from the body | `message_to_ticket_fields` |
| Severity and customer | a `[Sev A]` tag in the subject; the sender address maps to a customer | same |
| Calendars | each character of `availabilityView` from `getSchedule` is one time slot: 0 free, 1 tentative, 2 busy, 3 out of office | `read_availability`, `apply_calendars` |
| Send | `sendMail` returns 202; in dry-run mode the email goes to `outbox/` instead | `GraphNotifier` |
| Throttling | on 429/503, wait for `Retry-After` and retry | `HttpGraphClient._request` |
| Renewal | mail subscriptions expire within days; renew on a schedule | `renew_subscription` |
| Lifecycle events | Graph notifies `/graph/lifecycle` when a subscription is removed or needs reauthorisation | `web/app.py` |

Authentication uses the OAuth client-credentials flow through MSAL.

## 3. Three modes

Set `GRAPH_MODE` in `.env`:

| Mode | Reads mail and calendars | Sends mail | Needs |
|---|---|---|---|
| `mock` (default) | mock tenant | mock send, also written to `outbox/` | nothing |
| `dryrun` | **real** Graph | written to `outbox/` only | a Microsoft 365 tenant and an app registration |
| `live` | real | **real send** | same |

Recommended rollout: `mock` → `dryrun` (verify the mail and calendars it reads) → `live`.

### Try the full flow locally

```bash
python -m ticket_router graph-demo     # terminal: subscribe → calendars → three customer emails → de-dupe → send
python -m ticket_router serve          # web: open http://localhost:8000/inbox
```

On the Inbox page, send a customer email and watch it become a ticket, get routed and produce a notification. "Check calendars" queries the (mock) calendars and pushes back the projected start of anyone in a meeting.

## 4. Connecting a real tenant

1. **Register an app** in the Microsoft Entra admin center; note the tenant ID and client ID and create a client secret.
2. **Request the minimum application permissions** (admin consent required): `Mail.Read` (read the support mailbox), `Mail.Send` (send from the sender mailbox), `Calendars.ReadBasic` (free/busy only, no meeting content).
3. **Limit the scope.** The `Mail.Send` application permission can send as anyone in the organisation by default. Use Exchange Online **RBAC for Applications** to restrict the app to the support and sender mailboxes (it replaces Application Access Policies).
4. **Fill in `.env`**: `GRAPH_MODE=dryrun`, `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`, `GRAPH_SUPPORT_MAILBOX`, `GRAPH_SENDER`, `GRAPH_CLIENT_STATE` (a long random string) and `PUBLIC_BASE_URL` (a public https address).
5. **Subscribe** once the service is running: `python -m ticket_router graph-subscribe`.
6. **Renew daily** with any scheduler.
7. Watch `dryrun` for a few days, then switch to `live`.

The Graph code is tested against the mock tenant and mocked HTTP responses (request shapes, throttling retries, the handshake, de-duplication). Use `dryrun` for the first connection to a real tenant.

## 5. Deployment

### Docker

```bash
docker build -t ticket-router .
docker run -p 8000:8000 -e CONSOLE_PASSWORD=choose-a-password ticket-router
```

Python 3.12, non-root user, a `/healthz` health check. `.env`, caches and tests are excluded from the image (`.dockerignore`).

### GitHub Actions

`.github/workflows/ci.yml` runs on every push: install, the full test suite, a quick simulation, the Graph demo, and a Docker build. No API key is needed.

### Render

`render.yaml` is a Blueprint: in Render choose **New → Blueprint**, select the repository, and set `CONSOLE_PASSWORD` (required) and `ANTHROPIC_API_KEY` (optional; enables the LLM classifier and the agent). `GRAPH_CLIENT_STATE` is generated automatically and `GRAPH_MODE` defaults to `mock`.

Free-plan limits:

| Limit | Effect | Mitigation |
|---|---|---|
| sleeps after about 15 idle minutes; the first request takes about a minute | the Graph handshake needs a reply within 10 seconds | wake the service before subscribing; use a paid plan in production |
| ephemeral disk | SQLite is reset on every restart or deploy | fine for a demo; use managed Postgres in production |
| shared CPU | the web app is fine; full simulations are slow | run experiments locally; reports are committed |

Graph retries undelivered notifications for hours, so short sleeps lose no mail, but the service must be awake to create or renew a subscription.

## 6. Security checklist

- [ ] `CONSOLE_PASSWORD` is set for any public deployment
- [ ] `GRAPH_CLIENT_STATE` is a long random string, not in code
- [ ] secrets live only in `.env` or the hosting platform's environment variables; `.env` is git-ignored
- [ ] application permissions are only `Mail.Read`, `Mail.Send` and `Calendars.ReadBasic`, scoped with RBAC for Applications
- [ ] calendars are read as free/busy only, never meeting titles or content
- [ ] the audit log keeps every automatic decision and human change

## 7. References

- [Receive change notifications through webhooks](https://learn.microsoft.com/graph/change-notifications-delivery-webhooks)
- [subscription resource type](https://learn.microsoft.com/graph/api/resources/subscription)
- [Lifecycle notifications](https://learn.microsoft.com/graph/change-notifications-lifecycle-events)
- [user: sendMail](https://learn.microsoft.com/graph/api/user-sendmail)
- [calendar: getSchedule](https://learn.microsoft.com/graph/api/calendar-getschedule)
- [Limit mailbox access with RBAC for Applications](https://learn.microsoft.com/graph/auth-limit-mailbox-access)
