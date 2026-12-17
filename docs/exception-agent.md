# Exception agent, MCP server and TA console (v3)

## 1. Where the agent fits

The router has two paths:

- **High confidence → code.** Most tickets are routine. The expected-cost engine decides in milliseconds, for free, and the result is reproducible. This is the path the internship version automated.
- **Low confidence → agent → TA.** A ticket is flagged when the classifier is unsure (confidence < 0.6), rules had to be relaxed, or even the best option is risky (P(breach) ≥ 50% or P(hand-off) ≥ 35%). In the internship version these tickets went to the TA's queue to be investigated by hand. Now an agent does that first round of investigation and **proposes** an assignment; the TA approves, overrides or rejects it.

Because only flagged tickets reach the agent, cost and risk are bounded. This is "workflow first, agent for exceptions".

## 2. The graph (LangGraph)

```mermaid
flowchart TD
    S([start]) --> I[investigate<br/>the LLM chooses the next step]
    I -->|calls investigation tools| T[tools<br/>run read-only tools]
    T --> I
    I -->|no tool call| N[nudge<br/>ask it to continue]
    N --> I
    I -->|propose_assignment| C{check<br/>validate against hard constraints}
    C -->|invalid, retry up to 2 times| I
    C -->|valid| H[human_review<br/>pause and wait for the TA]
    C -->|still invalid| F[fallback<br/>use the engine's recommendation]
    I -->|step budget used up| F
    F --> H
    H -->|approve / override / reject| Z[finalize<br/>apply and write the audit log]
    Z --> E([end])
```

`human_review` uses LangGraph's `interrupt()`; the paused state is held by a checkpointer and resumed with `Command(resume=...)` when the TA decides. The agent model is `ChatAnthropic` with tools bound, set in `config/default.yaml` (`llm.agent_model`), with a step budget (`agent_max_steps`, default 8).

## 3. Tools

| Tool | Read-only? | Purpose |
|---|---|---|
| `get_team_status` | yes | who is on shift, who is busy, who knows what |
| `score_candidates` | yes | the engine's ranking and cost breakdown for the current category |
| `score_with_category` | yes | "if this is really a network issue, whom would the engine pick?" (test a hypothesis) |
| `find_similar_tickets` | yes | who solved similar tickets before, and were they handed on |
| `get_engineer_profile` | yes | skills, learned success rates, areas currently open |
| `propose_assignment` | proposal only | the final step: whom, why, how confident |

The agent reasons, but every number it sees comes from the same deterministic engine. It never invents an assignment score.

## 4. Five safeguards

1. **Read-only tools.** The agent has no tool that can assign a ticket.
2. **Code validation.** The `check` node verifies every proposal against the hard constraints (exists, on shift, language, skill threshold). What the LLM says does not count until code agrees; invalid proposals are sent back.
3. **Human approval.** Nothing is assigned until the TA approves, overrides or rejects.
4. **Untrusted input.** Ticket text is wrapped in `<ticket>` tags and instructions inside it are ignored.
5. **Fallback.** If the step budget runs out or proposals stay invalid, the engine's recommendation is used instead of getting stuck.

Every tool call, proposal and decision is written to the audit log.

## 5. Evaluation

`agent_eval.py` follows the usual recipe for evaluating agents:

1. **A fixed scenario set**: the 16 most ambiguous held-out tickets (two issues, misleading keywords, no keywords).
2. **A clear definition of "good"**: an engineer is *acceptable* if they are in the engine's top three when the engine is told the **true** category. The agent never sees the true category.
3. **Quality and cost together**: acceptable-pick rate and category accuracy versus the engine alone, plus tool calls, tokens and latency.
4. **Rescues and regressions counted separately**: how many classifier mistakes the agent fixed, and how many correct engine picks it broke.

### Choosing the baseline decides whether the test can show anything

The first run used the LLM classifier as the base. The engine and the agent both scored 16/16. That looks good but **proves nothing**: the classifier made no mistakes on these tickets, so there was nothing to correct. It only shows that the agent does not break correct answers.

This is a common evaluation trap: **a baseline that is already perfect cannot show an improvement.** The fix is a base that makes real mistakes, so there is something to catch. Two runs are reported:

| Base classifier | Category errors on these 16 | Wrong engine picks | Question answered |
|---|---|---|---|
| LLM (`--base llm`) | 0 | 0 | Does the agent make things worse? |
| TF-IDF (`--base tfidf`, default) | 6 | 5 | Does the agent catch upstream mistakes? |

### Results

| Metric | Engine only (TF-IDF) | Engine + agent |
|---|---|---|
| Picked an acceptable engineer | 69% (11/16) | **100% (16/16)** |
| Identified the true category | 62% (10/16) | **100% (16/16)** |
| Classifier mistakes corrected | | **6 of 6** |
| Wrong assignments rescued | | **5 of 5** |
| Correct assignments broken | | **0** |
| Mean tool calls / latency / tokens | | 3.8 / 5.6 s / about 9,400 |

With the LLM classifier as base: 16/16 for both, 3.2 tool calls, 5.5 s and about 8,600 tokens on average, no fallbacks.

Full reports: [`v3_agent_eval_tfidf.md`](../reports/v3_agent_eval_tfidf.md), [`v3_agent_eval_llm.md`](../reports/v3_agent_eval_llm.md).

### What this does and does not show

- The agent reliably finds the root cause behind misleading wording and repairs a cheap classifier's mistakes without damaging correct decisions.
- A single structured LLM call (about 2,000 tokens, 1.3 s) already classifies these tickets correctly. The agent costs roughly four times as much per ticket (about 9,400 tokens, 5.6 s), so it should **not** handle every ticket. It belongs on the exception path.
- 16 tickets is a small sample, and "acceptable" is defined by the engine given the true category. This measures whether the agent gets the category right and picks a reasonable person; it is not agreement with real TA decisions. That comparison needs shadow-mode data.
- Exceptions that are not about classification (everyone qualified is on leave or full, splitting a two-issue ticket) do not yet have their own scenario set; that is the next evaluation to add.

## 6. MCP server

The [Model Context Protocol](https://modelcontextprotocol.io) is the standard way for AI assistants to call external tools. With the server connected, an assistant can answer "Who is free for a Sev A network ticket right now?", "Why did T-1003 go to Sophie?" or "Approve the recommendation for T-1005".

Tools: `team_status`, `submit_ticket`, `explain_ticket`, `similar_tickets`, `pending_reviews`, `review_ticket`. Tools that change ownership are annotated as not read-only, so clients ask the user to confirm.

Client configuration (the `mcpServers` format used by MCP-compatible clients such as Cursor):

```json
{
  "mcpServers": {
    "ticket-router": {
      "command": "/path/to/your/env/bin/python",
      "args": ["-m", "ticket_router", "mcp"],
      "env": { "TICKET_ROUTER_HOME": "/path/to/ticket-router" }
    }
  }
}
```

The MCP server and the web console share one SQLite database (`data/runtime/ticket_router.db`), so a ticket created through an assistant appears in the console and in the same audit log.

## 7. TA console

`python -m ticket_router serve`, then open http://localhost:8000.

| Page | Contents |
|---|---|
| Dashboard | who is on shift, queues, projected Sev B wait, recent workload, skills, learning goals; recent tickets |
| New ticket | submit a ticket and route it immediately |
| Ticket | classification, decision and reasons, every candidate's cost breakdown, exclusions, emails sent; approve, override, reject or ask the agent |
| Reviews | every ticket waiting for a person, with the reason it was flagged |
| Inbox | v4: send a simulated customer email to the support mailbox and watch the Graph flow |
| Audit log | every decision: who, when, what and why |
| Reports | all generated reports |

Set `CONSOLE_PASSWORD` (user name `ta`) before exposing the console anywhere public.

## 8. Tests

| Test file | Covers |
|---|---|
| `test_cost_model.py` | cost units, tiers, end-of-shift effect, growth only on low-risk tickets, disabling components, flagging low classifier confidence, Bayesian learning, realistic-world run |
| `test_agent.py` | a scripted fake model drives the whole graph: investigate → propose → wait → approve; invalid proposals are rejected; a model that never proposes falls back to the engine; TA override; the evaluation runs end to end |
| `test_mcp.py` | a real MCP client session: tool list and safety annotations; submit → explain → approve |
| `test_web.py` | pages, submitting, approving, the Graph validation handshake, the mock mailbox, password protection |

None of them need an API key; GitHub Actions runs them on every push.
