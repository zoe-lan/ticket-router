# Ticket Router

[![CI](https://github.com/zoe-lan/ticket-router/actions/workflows/ci.yml/badge.svg)](https://github.com/zoe-lan/ticket-router/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**Live demo:** [ticket-router-diub.onrender.com](https://ticket-router-diub.onrender.com) (TA console, password-protected; access on request). Health check: [`/healthz`](https://ticket-router-diub.onrender.com/healthz). It runs on a free instance that sleeps when idle, so the first request can take about a minute.

**Automatic assignment of technical-support tickets.** Clear tickets are routed by a deterministic expected-cost engine; uncertain ones go to a propose-only AI agent and a human approves. A discrete-event simulator and evaluation sets show that the design works.

![architecture](docs/images/architecture_v4.png)

## Background

In a technical-support team, a Technical Advisor (TA) reads every new ticket and assigns it to an engineer by hand. The same problems keep coming back:

- the assignee is still busy with earlier tickets, so the new one waits;
- the ticket is outside the assignee's expertise, so it is handed on halfway through;
- the assignee is on leave or does not speak the customer's language;
- the TA spends hours a day sorting tickets instead of solving hard problems.

**During my technical-support internship** I was asked to automate this. I designed and launched a system for the **high-confidence path**: when a ticket's category and the right engineer were clear, rules decided (hard constraints, then a weighted score over skill, live workload, leave and language), and the engineer received an email through Microsoft Graph explaining why they were chosen. Tickets the rules could not decide confidently stayed with the TA, who handled them by hand.

**After the internship**, as tool-using AI agents matured, I extended the design to the **low-confidence path**: an agent now does the TA's first round of investigation on uncertain tickets and proposes an assignment, which the TA approves, overrides or rejects. This repository is a from-scratch, open-source re-implementation built on synthetic data. It rebuilds the deterministic core, adds a simulator and evaluation suite to prove it works, an LLM layer that reads messy ticket text, the exception agent, and a Microsoft Graph integration.

> All code and data here are original and synthetic. No internal data, tools, product names or customer information are used.

## How it works

| Path | When | What happens | Built |
|---|---|---|---|
| **High confidence → code** | the category is clear and a qualified engineer can start in time | hard filters remove anyone on leave, without the language or skill, or unable to start within the SLA; the cheapest remaining candidate (in expected working minutes) is assigned and emailed "why you" | internship design, rebuilt and extended here |
| **Low confidence → agent → TA** | the classifier is unsure, rules had to be relaxed, or even the best option risks a breach or a hand-off | a LangGraph agent investigates with read-only tools (team status, scoring, similar past tickets, engineer profiles) and proposes an assignment; code validates it; the TA decides | added after the internship |

The LLM **reads and investigates**; deterministic code **decides**; a person **approves exceptions**. Every entry point (customer email via Graph, the TA console, AI assistants via MCP) goes through one service and one audit trail.

## Results at a glance

All results come from a simulated 10-person team (90 tickets/day, 10 working days, 10 random seeds) and hand-written evaluation sets. They compare methods; they do not predict a real team.

| Question | Result |
|---|---|
| Does rule-based routing beat common practice? | P90 wait **190 min** vs 1,946 for round robin; reassignment rate **3.2%** vs 35.4%; **39% fewer** team hours |
| Can an LLM read messy tickets? | hard-ticket accuracy **97%** vs 53% (TF-IDF) and 3% (keyword rules); **48/48** on a held-out set |
| Does pricing everything in minutes help? | outcome cost per ticket **−18%** vs weighted scoring in a realistic world (wrong skill matrix, multi-issue tickets, customer tiers) |
| Does the agent add value on uncertain tickets? | starting from a cheap classifier that was wrong on 6 of 16 ambiguous tickets, the agent **corrected all 6** categories and **rescued all 5** wrong assignments, with **0** regressions |

### v1: rule-based routing vs baselines

| Strategy | P90 wait (min) | SLA breach | Reassignment | Mean resolution (min) | Team hours |
|---|---|---|---|---|---|
| **weighted (this project)** | **190** | **3.8%** | **3.2%** | **189** | **1,810** |
| skill_only | 1,392 | 24.5% | 3.2% | 503 | 1,755 |
| least_loaded | 1,011 | 29.7% | 34.3% | 649 | 2,861 |
| round_robin | 1,946 | 36.7% | 35.4% | 1,002 | 2,954 |
| random | 2,186 | 38.6% | 35.2% | 1,092 | 2,952 |

Giving everything to the top expert avoids hand-offs but overloads experts (P90 wait of about three working days). Taking turns looks fair but sends a third of tickets to people who cannot solve them. Times are in working minutes (1 day = 480).

### v2: reading the ticket

| Method | Accuracy (96 tickets) | Hard tickets (32) | Held-out (48, all hard) | Mean latency |
|---|---|---|---|---|
| keyword rules | 67.7% | 3.1% | 31.2% | 0.1 ms |
| TF-IDF + logistic regression | 84.4% | 53.1% | 58.3% | < 1 ms |
| **LLM, structured outputs** | **99.0%** | **96.9%** | **48/48** (95% CI lower bound ~93%) | 1.3 s |

Replaying each classifier's confusion matrix in the simulator, the LLM's reassignment rate is 3.4% against 3.2% with perfect categories: classification is no longer the bottleneck. The first prompt scored 96/96 because two of its examples overlapped the test set; this was caught, the prompt was rewritten, and a held-out set that is never used for tuning was added.

### v3: expected cost in a realistic world

| Strategy | Outcome cost per ticket (min) | P90 wait (min) | Breach rate (tier-weighted) | Sev A breach |
|---|---|---|---|---|
| weighted (v1) | 264 | 500 | 12.3% | 11.0% |
| **expected cost** | **217** | **285** | 7.2% | 9.5% |
| expected cost + learning | 218 | 299 | 7.1% | 9.5% |
| batch pull + learning | 224 | 284 | **4.7%** | 10.8% |

- Paired ablations with 95% confidence intervals test every factor; with 10 seeds only the customer-waiting cost is clearly significant on its own.
- One plausible idea was **rejected by the data**: reserving an expert for Sev A made every metric worse, because queues already let Sev A jump ahead. It ships switched off.
- Learning from outcomes cut the error in each person's hand-off risk from 0.11 to 0.04 but barely changed decisions: a more accurate model is not automatically a better decision.

### v3: the exception agent

| 16 ambiguous held-out tickets | Engine only (TF-IDF classifier) | Engine + agent |
|---|---|---|
| Picked an acceptable engineer | 69% | **100%** |
| Identified the true category | 62% | **100%** |
| Mean tool calls / latency / tokens | | 3.8 / 5.6 s / ~9,400 |

With an LLM classifier as the base, both score 16/16, which shows the agent does not break correct answers but cannot show improvement, so the evaluation deliberately uses a base that makes mistakes. The agent costs about four times a single classification call, which is why it only handles flagged exceptions.

Full reports: [`reports/`](reports/).

## Technical highlights

**Decision engine**
- Hard constraints separated from soft preferences, with a fixed relaxation order (capacity → skill → language; leave never relaxed) and low-confidence flags.
- Busyness measured as **projected start time** by replaying each engineer's queue, compared directly with the SLA.
- **Expected cost in working minutes**: handling time, customer wait, a logistic breach probability, hand-off risk, end-of-shift spill-over, fairness, context switching, fatigue, escalation risk and a growth bonus. Every price is configurable and arguable in business terms.
- **Beta-Bernoulli learning** of each person's real success rate, with the skill matrix as the prior; learning cannot bypass safety thresholds.
- **Batch matching** with the Hungarian algorithm on the cost matrix, after urgency ordering.

**Evaluation**
- **SimPy discrete-event simulator** that calls the same engines as production; common random numbers and 10 seeds; separate random streams so new features never shift old results.
- **Paired ablations** with 95% confidence intervals; weight-sensitivity and load stress tests.
- Hand-written bilingual evaluation set plus a **held-out set**; a prompt-leakage incident found and fixed.
- **Business-impact replay** of each classifier's confusion matrix in the simulator.
- **Agent evaluation** with a fixed scenario set, an explicit definition of "acceptable", rescue and regression counts, and cost and latency.

**LLM and agent engineering**
- **Structured outputs** (Pydantic schema, enum categories) through the Anthropic Messages API, OpenAI or Azure OpenAI behind one interface.
- Ticket text treated as **untrusted input** (prompt-injection containment); content-addressed cache keyed on the prompt itself; token and latency accounting.
- **LangGraph** agent: read-only tools, code validation of every proposal, `interrupt()` for human approval with a checkpointer, fallback to the engine, full audit log.
- **MCP server** exposing the router to AI assistants, with read-only and destructive tools annotated.

**Integration and delivery**
- **Microsoft Graph** mail webhook: validation handshake, `clientState` check, 202-then-background processing, message-ID de-duplication, `getSchedule` availability, `sendMail`, 429 `Retry-After` handling, MSAL client credentials; mock / dry-run / live modes; least-privilege permissions scoped with RBAC for Applications.
- **FastAPI** TA console and JSON API with HTTP Basic auth; SQLite store with an audit table.
- **59 tests** that need no API key; **GitHub Actions** CI; non-root **Docker** image with a health check; **Render** blueprint.

## Tech stack

| Area | Tools |
|---|---|
| Core | Python 3.11+, NumPy, SciPy, PyYAML, Pydantic |
| Simulation and ML | SimPy, scikit-learn, Matplotlib |
| LLM and agent | Anthropic Messages API, OpenAI / Azure OpenAI SDKs, LangGraph, LangChain, Model Context Protocol |
| Web and integration | FastAPI, Jinja2, Uvicorn, httpx, MSAL, Microsoft Graph |
| Delivery | pytest, GitHub Actions, Docker, Render |

## Quick start

```bash
# Python 3.11+ (3.12 recommended)
python -m venv .venv && source .venv/bin/activate
pip install -e ".[all]"
pytest                                      # 59 tests, ~10 seconds, no API key needed

python -m ticket_router demo                # route 6 sample tickets, write emails to outbox/
python -m ticket_router simulate            # v1 strategy comparison (~30 s)
python -m ticket_router eval                # v2 classifier evaluation
python -m ticket_router impact              # v2 business impact
python -m ticket_router v3                  # v3 experiments (~1.5 min)
python -m ticket_router graph-demo          # v4: mail in → route → mail out, mock Microsoft 365 tenant
python -m ticket_router serve               # TA console on http://localhost:8000
python -m ticket_router mcp                 # MCP server (stdio)
```

To use the LLM classifier and the agent, copy `.env.example` to `.env` and fill in one provider:

```bash
python -m ticket_router eval --with-llm
python -m ticket_router demo --classifier llm
python -m ticket_router agent-eval          # --base tfidf (default) or --base llm
```

LLM answers are cached in `.cache/llm/`, so re-runs cost nothing.

## Project layout

```
config/default.yaml          weights, prices, thresholds, simulation and LLM settings
data/                        synthetic team, demo tickets, evaluation and held-out sets
src/ticket_router/
  taxonomy.py models.py state.py      vocabulary, data model, live team state, learned skills
  scoring.py cost_model.py            v1 weighted engine, v3 expected-cost engine
  strategies.py                       baselines, expected cost, batch matching
  simulation.py experiments.py        simulator and experiments
  understanding/                      keyword, TF-IDF and LLM classifiers
  evaluation.py reporting.py          evaluation, figures and reports
  service.py store.py history.py      shared service, SQLite audit store, similar-ticket search
  agent.py agent_eval.py              exception agent and its evaluation
  mcp_server.py web/                  MCP server, FastAPI console and Graph webhook
  graph_api.py notify.py              Microsoft Graph client, mock tenant, notifications
  router.py demo.py cli.py            pipeline, demo and command line
reports/                     generated reports and figures
docs/                        design documentation
tests/                       pytest suite
Dockerfile render.yaml .github/workflows/ci.yml
```

## Documentation

| Document | Contents |
|---|---|
| [Design decisions](docs/design-decisions.md) | the problem, metrics, baselines, a map of the dimensions a production router needs, and the decision records behind every major choice |
| [Architecture](docs/architecture.md) | components, one ticket's journey, data model, storage |
| [Routing engine](docs/routing-engine.md) | hard filters, weighted scoring with a worked example, expected cost, learning, batch matching |
| [Simulation](docs/simulation.md) | simulator assumptions, fair-comparison method, experiments and ablations |
| [Ticket understanding](docs/ticket-understanding.md) | classifiers, prompt design, evaluation, the leakage lesson, business impact |
| [Exception agent](docs/exception-agent.md) | agent graph, tools, safeguards, evaluation, MCP server, TA console |
| [Graph and deployment](docs/graph-and-deployment.md) | webhook flow, modes, permissions, Docker, CI, Render |

## Limitations

- All data is synthetic. Simulator results depend on stated assumptions and compare strategies; they are not forecasts.
- Prices in the expected cost are starting points; a real deployment needs them agreed with the business.
- The evaluation sets are small (96, 48 and 16 tickets) and share one author; real tickets should be replayed in shadow mode before launch.
- The Graph integration is tested against a mock tenant and mocked HTTP responses; the first real connection should use dry-run mode.

## License

MIT. See [LICENSE](LICENSE).
