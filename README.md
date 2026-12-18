# Ticket Router

**Automatic assignment of technical-support tickets.** Clear tickets are routed by code; uncertain ones are investigated by an AI agent and approved by a person.

Live demo: [ticket-router-diub.onrender.com](https://ticket-router-diub.onrender.com) (password-protected TA console, access on request; the free instance may take a minute to wake up).

![architecture](docs/images/architecture_v4.png)

## Background

In a support team, a Technical Advisor (TA) reads every new ticket and assigns it by hand. Tickets wait behind busy engineers, land with people outside their expertise, or go to someone on leave.

- **During my internship** I designed and launched the **high-confidence path**: when a ticket's category and the right engineer were clear, rules assigned it and emailed the engineer the reasons through Microsoft Graph. Everything else stayed with the TA.
- **After the internship**, as AI agents matured, I added the **low-confidence path**: an agent now investigates uncertain tickets and proposes an assignment for the TA to approve.

This repository is a from-scratch rebuild on synthetic data, with a simulator and evaluation sets that test every design choice. No internal data, tools or names are used.

## How it works

**1. Every assignment explains itself.** Hard rules remove anyone on leave, without the language or skill, or unable to start in time. The rest are compared on expected cost in working minutes: handling time, customer wait, SLA risk, hand-off risk and workload.

![decision page](docs/images/console_decision.png)

**2. The engineer gets the reasons by email** (Microsoft Graph `sendMail`, mock tenant by default).

![assignment email](docs/images/console_email.png)

**3. Uncertain tickets wait for the agent and a human.** The agent uses read-only tools (team status, scoring, similar past tickets) and proposes; code validates the proposal; the TA approves, overrides or rejects.

![review queue](docs/images/console_reviews.png)

## Results

Simulated 10-person team, 90 tickets a day, 10 random seeds. The numbers compare methods; they are not forecasts for a real team.

**Rules beat common practice.** P90 wait 190 min vs 1,946 for round robin; reassignments 3.2% vs 35.4%.

![strategy comparison](reports/figures/v1_strategy_metrics.png)

**An LLM reads messy tickets far better.** 48/48 on held-out hard tickets, vs 58% for TF-IDF and 31% for keyword rules.

![classifier accuracy](reports/figures/v2_accuracy.png)

**Pricing every factor in minutes helps.** Outcome cost per ticket falls 18% versus weighted scoring in a more realistic world (wrong skill matrix, multi-issue tickets, customer tiers).

![v3 strategies](reports/figures/v3_strategies.png)

**The agent fixes what a cheap classifier gets wrong.** It corrected all 6 misclassified tickets and broke none.

![agent evaluation](reports/figures/v3_agent_eval_tfidf.png)

Full reports, including ablations and an idea the data rejected: [`reports/`](reports/).

## Built with

Python · SimPy · scikit-learn · SciPy · Anthropic Messages API (structured outputs) · LangGraph · Model Context Protocol · FastAPI · Microsoft Graph · Docker · GitHub Actions · Render

- Hard constraints, then **expected cost in working minutes**; skill **learned from outcomes** (Beta posterior); **batch matching** with the Hungarian algorithm
- **Discrete-event simulator** with common random numbers and **paired ablations** with 95% confidence intervals
- **Held-out evaluation set** added after catching a prompt leak; classifier errors replayed in the simulator to price them
- **Propose-only agent**: read-only tools, code validation, human approval through LangGraph `interrupt()`
- **Graph webhook** with validation handshake, `clientState` check and de-duplication; **MCP server**; 59 tests without an API key

## Run it

```bash
pip install -e ".[all]"
pytest                                  # 59 tests, no API key needed
python -m ticket_router serve           # TA console on http://localhost:8000
python -m ticket_router simulate        # strategy comparison
```

The LLM classifier and the agent need an API key in `.env` (see `.env.example`).

## Docs

[Design decisions](docs/design-decisions.md) · [Architecture](docs/architecture.md) · [Routing engine](docs/routing-engine.md) · [Simulation](docs/simulation.md) · [Ticket understanding](docs/ticket-understanding.md) · [Exception agent](docs/exception-agent.md) · [Graph and deployment](docs/graph-and-deployment.md)
