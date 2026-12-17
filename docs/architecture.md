# Architecture and data model

## 1. The system at a glance

![architecture v3 + v4](images/architecture_v4.png)

Three entry points (customer email through Microsoft Graph, the TA web console, and AI assistants through MCP) all call the same `RouterService`, so there is one set of rules and one audit trail. The LLM reads tickets and investigates exceptions; deterministic code makes the decision; a person approves exceptions.

The original v1/v2 view separates the **online path** (what happens to one ticket) from the **offline lab** (the simulator and evaluation sets that show the design works):

![architecture v1 + v2](images/architecture.png)

Vector versions of both diagrams are in [`images/`](images/).

## 2. One ticket's journey

```mermaid
sequenceDiagram
    autonumber
    participant C as Customer
    participant S as RouterService (service.py)
    participant U as Understanding (understanding/)
    participant E as Cost engine (cost_model.py)
    participant T as TeamState (state.py)
    participant A as Exception agent (agent.py)
    participant P as TA
    participant N as Notifier (notify.py / graph_api.py)
    participant W as Engineer

    C->>S: new ticket (email via Graph webhook, console or MCP)
    S->>U: predict(title, body)
    U-->>S: category, secondary category, complexity, summary, confidence
    S->>E: decide(ticket, team, now)
    E->>T: who is on leave or in a meeting? when could each person start?
    T-->>E: team state
    E-->>S: recommended engineer, cost breakdown, needs_review?
    alt high confidence
        S->>T: on_assigned()
        S->>N: send("why you" email)
        N-->>W: assignment email
    else low confidence
        S->>A: investigate(ticket)
        A-->>S: proposal (validated against the hard constraints)
        S->>P: waiting for review
        P-->>S: approve / override / reject
        S->>N: send email to the approved engineer
    end
```

## 3. Module map

| File | Responsibility | Version |
|---|---|---|
| `taxonomy.py` | Shared vocabulary: 8 categories, severities, SLAs. Tickets and the skill matrix use the same codes | v1 |
| `models.py` | `Ticket`, `Engineer`, loading `data/team.yaml` | v1 |
| `state.py` | `TeamState`: queues, leave, recent workload, handling-time history, learned skill beliefs | v1, v3 |
| `scoring.py` | v1 engine: hard filters, weighted score, rule relaxation, confidence, explanations | v1 |
| `cost_model.py` | v3 expected-cost engine (inherits the v1 filters and relaxation) | v3 |
| `strategies.py` | One interface for all strategies: four baselines, weighted, expected cost, batch pull | v1, v3 |
| `config.py`, `config/default.yaml` | Every weight, price, threshold and simulation setting | v1–v4 |
| `data_gen.py` | Synthetic data: bilingual ticket templates, arrival streams, leave calendars, training text | v1 |
| `simulation.py` | SimPy discrete-event simulator and metrics | v1, v3 |
| `experiments.py` | Strategy comparison, stress test, weight sensitivity, v3 ablations | v1, v3 |
| `reporting.py` | Figures and Markdown reports | v1–v3 |
| `understanding/` | `base.py` common `Prediction`; `keyword.py`, `ml.py` (TF-IDF), `llm.py` (structured outputs + cache); `confusion.py` replays classifier errors in the simulator | v2 |
| `evaluation.py` | Classifier evaluation and business-impact study | v2 |
| `service.py`, `store.py` | Shared service layer; SQLite storage and audit log | v3 |
| `history.py` | Similar-ticket search | v3 |
| `agent.py`, `agent_eval.py` | LangGraph exception agent and its evaluation | v3 |
| `mcp_server.py` | MCP server | v3 |
| `web/app.py`, `web/templates/` | TA console, JSON API, Graph webhook endpoints | v3, v4 |
| `graph_api.py` | Microsoft Graph client, mock tenant, webhook processing, calendar availability | v4 |
| `notify.py` | Email content and the `Notifier` interface | v1, v4 |
| `cli.py` | `python -m ticket_router ...` | v1–v4 |

## 4. How the simulator reuses the router

The simulator does not have its own copy of the logic. It calls **the same engines**; only the source of time and events differs (the real world versus random numbers).

```mermaid
flowchart LR
    G[data_gen.py<br/>ticket stream and leave] --> SIM[simulation.py<br/>SimPy event loop]
    N[confusion matrix<br/>v2 classifier errors] -.optional.-> SIM
    SIM -->|each arrival| ST[strategies.py<br/>pick a person]
    ST --> SC[scoring.py / cost_model.py]
    SC --> TS[(state.py<br/>TeamState)]
    SIM -->|start / finish / hand-off| TS
    SIM --> M[metrics<br/>wait, SLA, reassignment, hours, fairness, outcome cost]
    M --> REP[reporting.py<br/>reports and figures]
```

## 5. Three principles

1. **The router only sees what is knowable in reality.** Fields such as a ticket's `true_category` and `complexity`, or an engineer's `speed`, are marked HIDDEN and used only by the simulator. The router has to read the category from text and learn speed and skill from history, just like in production, so simulated results cannot cheat.
2. **Anything that changes lives in configuration.** Weights, prices, thresholds and SLAs are in `config/default.yaml`.
3. **The core does not depend on outside systems.** Classifiers and notifiers sit behind interfaces. The whole project runs without a mailbox or an API key.

## 6. Data model

### Shared vocabulary (`taxonomy.py`)

The ticket classifier and the skill matrix share these eight codes. Without one vocabulary, a ticket that says "login problem" cannot be matched to a skill listed as a product name.

| Code | Typical issues | Base handling time (Sev B, min) |
|---|---|---|
| `identity_access` | sign-in failures, lockouts, MFA, permissions | 90 |
| `email_delivery` | missing mail, bounces, spam, meeting invites | 120 |
| `network_connectivity` | VPN, DNS, proxy, certificates, timeouts | 150 |
| `file_sync_storage` | sync failures, conflict copies, restore, quota | 110 |
| `billing_license` | charges, refunds, invoices, licence counts | 60 |
| `performance_crash` | crashes, freezes, high CPU | 180 |
| `data_database` | slow queries, import/export, backups, report data | 200 |
| `api_integration` | 401/429/500, webhooks, SDKs, connectors | 160 |

| Severity | Meaning | SLA (working minutes to start) | Load weight | Duration multiplier |
|---|---|---|---|---|
| A | outage or many users affected | 60 | 2.0 | 1.3 |
| B | one user or feature blocked | 240 | 1.5 | 1.0 |
| C | question or minor issue | 480 | 1.0 | 0.8 |

All times are **working minutes**: one day is 480 minutes; nights and weekends are skipped.

### `Ticket`

| Field | Visible to | Notes |
|---|---|---|
| `id`, `created_at`, `title`, `body`, `language`, `severity`, `customer_id` | everyone | known when the customer submits |
| `category`, `category_confidence` | router | filled in by the understanding step; `None` means unknown (manual triage) |
| `secondary_category`, `complexity_level` | router | from the LLM (v3) |
| `customer_tier` | router | from the CRM; simulated by customer ID (C001–C005 strategic, C006–C030 premium) |
| `escalation_risk` | router | the same customer is back with the same issue |
| `true_category`, `true_secondary`, `complexity` | **hidden** | used only by the simulator and evaluation |

### `Engineer` and `data/team.yaml`

```yaml
- id: e01
  name: Lina Zhou
  email: lina.zhou@example.com
  languages: [zh, en]
  max_concurrent: 3          # tickets worked in parallel
  speed: 1.00                # hidden: true speed, never seen by the router
  skills: {identity_access: 0.90, email_delivery: 0.80, billing_license: 0.50}
  learning_goals: []         # v3: areas this person wants to grow into
```

Unlisted categories default to skill 0.1. The synthetic team deliberately includes two generalists and people who speak only Chinese or only English, to exercise the language constraint and workload concentration.

### `TeamState` (`state.py`)

| Content | Used for |
|---|---|
| `in_progress` and `queued` per person | projected wait |
| leave days; `meeting_until` (v4, from calendars) | availability |
| recent assignment log | fairness |
| recent customers | continuity |
| `HandlingTimeStats` | median handling time with shrinkage |
| `SkillBeliefs` (v3) | success / hand-off counts per person and area, updated with Bayes' rule |
| recent Sev A starts, minutes worked, `remaining_shift()`, `open_categories()`, `free_slots()` | fatigue, end of shift, context switching, capacity |

State changes through `on_assigned` → `on_started` → `on_finished` (records the real duration and a success) or `on_released` (records a hand-off).

### `AssignmentDecision`

| Field | Notes |
|---|---|
| `engineer_id` | the chosen person; `None` sends the ticket to the TA |
| `total_score` / expected cost | of the winner |
| `confidence`, `needs_review`, review reasons | whether a person must look at it |
| `relaxed` | which rules were relaxed to find someone |
| `candidates` | every candidate with their full breakdown |
| `excluded` | removed candidates and why |

The full object is stored, so months later anyone can see why a ticket went to a given person.

### `Prediction` and `TicketUnderstanding`

Every classifier returns a `Prediction`: category (or `None` to abstain), confidence, language, summary, latency, token counts, whether it came from the cache, and any error. The LLM's structured output is a Pydantic model:

| Field | Type | Notes |
|---|---|---|
| `category` | one of 8 codes | the root problem |
| `secondary_category` | one of 8 codes or null | a second issue, if any |
| `language` | zh / en | |
| `severity_suggestion` | A / B / C | can flag a severity the customer chose wrongly |
| `complexity` | low / medium / high | estimated difficulty |
| `error_codes` | list of strings | codes mentioned in the ticket |
| `summary` | string | one-line English summary for the engineer |
| `confidence` | 0..1 | self-reported confidence |

### Storage (`store.py`, SQLite)

| Table | Contents |
|---|---|
| `tickets` | ticket text, classification, status, owner |
| `decisions` | each decision: recommendation, cost, review flag, every candidate's breakdown, exclusions |
| `reviews` | approve / override / reject, by whom, with a note |
| `agent_runs` | agent proposal, tool calls, tokens |
| `notifications` | emails sent (mode: outbox / graph-mock / graph-live) |
| `audit` | every automatic and human action |
| `processed_messages` | Graph message IDs already handled (unique key, for de-duplication) |

## 7. Production concerns

- **Idempotency.** A notification for the same email can arrive twice; it must never be assigned twice (`processed_messages`).
- **Concurrency.** When two tickets arrive together, taking someone's free capacity must be atomic.
- **Email is not the system of record.** A production version writes the owner back to the ticketing system.
- **Least privilege.** Exchange Online RBAC for Applications limits the app to the support and sender mailboxes. See [`graph-and-deployment.md`](graph-and-deployment.md).
