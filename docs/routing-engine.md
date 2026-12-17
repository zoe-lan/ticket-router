# Routing engine

Two engines share the same hard filters and relaxation rules:

- **v1 weighted scoring** (`scoring.py`): filter, then score each candidate 0–1 on a few dimensions.
- **v3 expected cost** (`cost_model.py`): filter, then price every factor in working minutes and pick the cheapest candidate.

Why the engine makes the decision instead of an LLM is explained in [`design-decisions.md`](design-decisions.md) (D2).

---

## 1. Hard filters

Like hiring: first remove anyone who does not meet a must-have, then rank the rest.

| Rule | Removed when | Why it is hard |
|---|---|---|
| Leave | out of office today, or in a meeting (v4 calendars) | nobody would work the ticket |
| Language | does not speak the ticket's language | cannot talk to the customer |
| Skill | skill < 0.3; Sev A requires ≥ 0.6 | urgent tickets are not practice material |
| Capacity | projected start later than the SLA | assigning guarantees a breach |

**Projected start** (`projected_wait` in `state.py`) replays the person's queue on paper: remaining time on tickets in progress, higher-priority tickets ahead, and how many tickets they work in parallel. The earliest free moment is the answer.

## 2. v1: weighted scoring

| Dimension | Computed as | Default weight |
|---|---|---|
| `skill` | skill-matrix value for the category | 0.40 |
| `wait` | `1 − projected wait / SLA`; can start now = 1 | 0.30 |
| `fairness` | r = recent 2-day workload ÷ team average; score `2 − r` clipped to 0..1 | 0.15 |
| `continuity` | served this customer in the last 5 days = 1, else 0 | 0.15 |
| `speed` | how much faster than the team in this category | 0 (off; see D4 in the design decisions) |

```
score = (0.40·skill + 0.30·wait + 0.15·fairness + 0.15·continuity + 0·speed) / sum of weights
```

### Worked example: T-1001

From `python -m ticket_router demo`:

> **T-1001** (Sev B, English, customer C017) *Can't sign in after changing my password* → `identity_access`

This morning (`data/demo_state.yaml`): Jason is on leave, Lina already has four open tickets, Sophie recently served customer C017.

**Step 1: hard filters remove six people.**

| Engineer | Reason |
|---|---|
| Jason Li | on leave |
| Mei Lin | Chinese only; this ticket is in English |
| Kevin Wang, David Smith, Arjun Patel, Hao Zhang | identity skill 0.1, below 0.3 |

**Step 2: score the remaining four.**

| Engineer | skill | wait | fairness | continuity | score |
|---|---|---|---|---|---|
| **Sophie Chen** | 0.60 | 1.00 | 1.00 | **1.00** | **0.840** |
| Grace Liu | 0.75 | 1.00 | 0.94 | 0 | 0.741 |
| Yuki Tan | 0.50 | 1.00 | 1.00 | 0 | 0.650 |
| Lina Zhou | **0.90** | 0.79 | **0.00** | 0 | 0.598 |

- **Lina has the highest skill but ranks last.** Her recent workload is 3.8x the team average (fairness 0) and her queue frees up in 50 minutes (wait `1 − 50/240 = 0.79`). That is exactly the original problem: the best person is already overloaded.
- **Sophie (0.60) beats Grace (0.75)** on continuity: she already knows this customer.

Is that right? Both views are defensible: both are qualified and the customer does not have to re-explain, but an identity issue may be technical enough that 0.15 of skill matters more. If the team prefers the second view, it lowers `continuity` and raises `skill` in the config. **The engine's value is not a single correct answer; it turns the trade-off into transparent, adjustable parameters.**

**Step 3: the email.**

```text
Hi Sophie,

A new ticket has been assigned to you.

  Ticket:    T-1001  (Sev B, language: en, customer C017)
  Title:     Can't sign in after changing my password
  Category:  Identity & sign-in (detected by keyword, confidence 1.00)
  Start by:  within 240 working minutes (first-response SLA)

Why you:
  - Skill match for Identity & sign-in: 0.60 (from the team skill matrix)
  - Can start right away (SLA for Sev B: start within 240 min)
  - Recent workload score: 1.00 (1.0 = at or below team average over the last 2 days)
  - You worked with this customer recently, so you already have context
  - Runner-up: Grace Liu (score 0.74 vs yours 0.84)

Not the right person? Reply "decline" and the ticket goes back to the queue.
```

"Why you" and "Runner-up" build trust: engineers see they were not picked at random, and who is next if they decline.

### Relaxation and confidence

If nobody qualifies, rules are relaxed one at a time: **capacity → skill → language**. **Leave is never relaxed.** Any relaxation marks the decision low-confidence and copies the TA. A decision is also flagged when the top score is below `min_top_score` (0.55). Try it: add `e02` to `out_of_office_today` in `data/demo_state.yaml`; the Sev A Chinese VPN ticket then finds nobody who speaks Chinese with network skill ≥ 0.6, and the engine relaxes and flags it.

### When the category is wrong: T-1006

T-1006 ("the app closes while exporting data") is really a crash, but keyword rules see "export" and "data" and say `data_database`, with confidence 1.00. It goes to Grace (database 0.6, crash 0.1). A perfect engine with a wrong input still makes a wrong decision, and keyword "confidence" only counts matched words. This is the motivation for v2 ([`ticket-understanding.md`](ticket-understanding.md)). With `--classifier oracle` or `--classifier llm`, T-1006 goes to the crash specialist.

---

## 3. v3: expected cost

Weighted scores have weights without meaning: what does "skill 0.40" mean, and why not 0.45? v3 converts every factor into **working minutes** and picks the cheapest candidate:

```
expected cost = handling time
              + customer wait (min) × 0.5 × tier multiplier
              + P(breach) × breach penalty × tier multiplier
              + P(hand-off) × rework cost
              + work left after the end of the shift × 0.3
              + fairness, context switching, fatigue, escalation-risk and reserve costs
              − growth bonus
```

### Worked example

A Sev B ticket (SLA 240 minutes) from a premium customer (tier multiplier 1.5); candidates A and B:

| | A: expert, busy | B: average, free |
|---|---|---|
| Expected handling time | 90 min | 130 min |
| Wait before starting | 200 min | 0 min |
| Waiting cost = wait × 0.5 × 1.5 | 150 | 0 |
| Breach probability | about 34% (close to 240) | about 2% |
| Breach cost = p × 240 × 1.5 | about 122 | about 6 |
| Hand-off probability | 5% | 15% |
| Rework cost = p × (half the handling time + 60 × 1.5) | about 7 | about 23 |
| **Total** | **about 369** | **about 159** |

B wins: the customer cannot wait, and B is good enough. For a Sev C ticket from a standard customer, A might win.

Three benefits:

1. **Every number can be argued in business terms.** "Missing a Sev B SLA costs about four hours of engineer time" is something a manager can accept or push back on.
2. **New factors are easy to add**: anything that can be priced in minutes.
3. **Trade-offs are directly comparable**, because every term is in the same unit.

**Breach probability is an S-curve.** Projected wait is an estimate, so breaching is a probability: near 0 well below the SLA, near 1 well above, about 50% at the SLA. A logistic function models it; its steepness reflects how uncertain the wait estimate is.

**Prices are business decisions.** The defaults (breach penalties 600 / 240 / 120 for Sev A / B / C, waiting at 0.5 per minute, tier multipliers 1 / 1.5 / 2.5) are starting points. In a real deployment they are agreed with the manager and the TA, then checked in the simulator. All of them live under `cost:` in `config/default.yaml`.

### Implementation

- `ExpectedCostEngine` inherits from the v1 `ScoringEngine`, so **hard filters and relaxation are identical**.
- `cost_components()` returns eleven components in minutes per candidate, plus the intermediate `p_breach` and `p_fail`.
- `decide()` picks the lowest total and flags an exception when rules were relaxed, the best option still has P(breach) ≥ 50% or P(hand-off) ≥ 35%, or the classifier's confidence is below 0.6.
- `disabled=(...)` switches off any component; the ablation study uses it.
- **Safety detail:** skill thresholds (Sev A needs ≥ 0.6) still use the skill matrix. What the system learns enters only through the hand-off probability, so learning can change choices but can never quietly bypass a safety rule.

---

## 4. Learning each person's real skill

The skill matrix is self-reported: some people over- or under-rate themselves, others improve quickly. The matrix is treated as a **prior** and corrected with outcomes, using **Beta-Bernoulli updates** (`SkillBeliefs` in `state.py`):

- For each person and area, keep two counts: successes and hand-offs.
- Start as if the person had already handled 6 tickets at the matrix level (prior strength 6). The prior success rate is `0.55 + 0.43 × skill`, so a matrix value of 0.5 starts at about 77%, i.e. about 4.6 successes out of 6.
- Each finished ticket adds 1 to the matching count; estimated success = successes ÷ total.

Example: someone at 0.5 who then solves 20 tickets and hands on 1 moves to (4.6 + 20) ÷ (6 + 21) ≈ 91%.

**Result.** Learning cuts the error in each person's estimated hand-off risk from 0.11 to 0.04, but barely changes business outcomes here, because the hard filters already block most bad matches. **A more accurate model is not automatically a better decision**: first ask whether the better information would change any decision.

**Blind spot: exploration.** Someone below a hard threshold never gets a ticket, so the system never learns they improved. The growth bonus is a mild form of exploration (only low-risk Sev C standard tickets go to people with matching learning goals); a contextual bandit is on the roadmap.

---

## 5. From one-by-one to global matching

- **Push** (v1): assign the moment a ticket arrives, into a personal queue.
- **Pull**: tickets wait in a shared queue and are assigned when someone frees up.

Push commits too early: at assignment time A looks free in two hours, then B frees up first while the ticket sits in A's queue. Pull decides later, with more information.

When several tickets and several free slots exist at once, first-come-first-served is not optimal. This is the **assignment problem**, solved with the Hungarian algorithm (`scipy.optimize.linear_sum_assignment`). Two concerns are separated (`BatchPullStrategy`):

1. **Who goes first:** urgency order (severity and the share of SLA already used).
2. **Who gets what:** the optimal pairing on the expected-cost matrix.

Sev A never waits in the shared queue; it is pushed at once.

**Result.** Batch matching lowers the tier-weighted breach rate from 7.1% to 4.7%, but the Sev A breach rate rises slightly (10.8% vs 9.5%): experts' slots are filled more consistently, so an urgent ticket is less likely to start immediately. There is no free lunch; it depends on what the team values most.

---

## 6. An idea the data rejected: reserving capacity for Sev A

"Always keep an expert free for Sev A" sounds right. It was implemented as a cost component: when an ordinary ticket would take an expert's last free slot, add the probability that a Sev A only they can handle arrives in the meantime, times a price.

| Reserve price | Outcome cost per ticket | Sev A breach rate |
|---|---|---|
| 0 (off) | 218 | 9.5% |
| 150 | 232 | 12.1% |
| 300 | 247 | 10.9% |
| 600 | 265 | 10.8% |

The higher the price, the worse the outcome, and the Sev A breach rate does not fall. Each queue already lets Sev A jump ahead, so the first free slot goes to it anyway; an empty reserved slot only makes other tickets wait. The component ships off (`reserve_cost: 0`), and the code remains for teams without priority queues.

All numbers above come from [`reports/v3_advanced_routing.md`](../reports/v3_advanced_routing.md); the ablation method is in [`simulation.md`](simulation.md).
