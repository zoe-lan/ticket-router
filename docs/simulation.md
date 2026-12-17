# Simulation and experiments

Code: `simulation.py`, `experiments.py`, `data_gen.py`. Reports: [`v1_strategy_comparison.md`](../reports/v1_strategy_comparison.md), [`v3_advanced_routing.md`](../reports/v3_advanced_routing.md).

## 1. Why a discrete-event simulator

There is no real historical data in this repository, so the router is tested on a virtual team. A discrete-event simulation only processes the moments when something happens (a ticket arrives, someone starts, finishes or hands on) and skips the time in between, so ten working days run in well under a second. It uses **SimPy**: each engineer is a `PriorityResource` with one slot per parallel ticket, and Sev A tickets jump the queue.

The simulator calls **the same engines** as the online router (see [`architecture.md`](architecture.md)); only the source of time and events differs.

## 2. Assumptions

"Are the numbers credible?" The honest answer: credible under these assumptions, and the simplifications are known.

| Aspect | Assumption | Where |
|---|---|---|
| Time | working time only: 1 day = 480 minutes, nights and weekends skipped | `taxonomy.py` |
| Arrivals | Poisson, 90 tickets per day on average | `config/default.yaml` |
| Ticket mix | category, severity and language drawn from fixed shares; 150 customers with a few very active ones (Zipf) | same |
| Parallel work | 3 tickets per person (4 for the two generalists); extra tickets queue, Sev A first | `data/team.yaml` |
| Duration | `category base × severity multiplier × hidden complexity × personal speed × skill factor × noise` | `simulation.true_duration` |
| Skill factor | skill 1.0 → 0.8x time; skill 0 → 1.6x time | same |
| Hand-offs | even experts hand on 3% of tickets (e.g. another team is needed); the probability rises quickly below skill 0.4 and reaches 80% at skill 0; 30–60% of the work is already done | `config/default.yaml` |
| After a hand-off | the category is corrected and the router reassigns (never to someone who already tried); at most 3 hand-offs | `simulation.py` |
| Leave | 8% chance per person per day; no new work that day | `config/default.yaml` |
| Unknown category | waits 30 minutes for manual triage (v2) | same |

### Known simplifications

- Handling time counts as occupying a parallel slot, including time waiting for the customer.
- In the v1 world the skill matrix is exactly right. (v3 relaxes this.)
- Service quality and satisfaction are not modelled; the average skill of the final handler is the proxy.
- The TA has unlimited triage capacity (a fixed 30-minute delay, no queue).
- Someone going on leave finishes current work but starts nothing new.

So the results **compare strategies**; they do not predict a specific real team.

## 3. Fair comparisons

**Common random numbers.** Under one seed, all strategies face exactly the same tickets, hidden complexity, leave and hand-off "luck". The random draws are made once per ticket when it is generated (`data_gen.SimTicket`) and reused whoever gets it, so differences come only from the strategy.

**Multiple seeds.** Every experiment runs seeds 1–10 and reports mean ± sd. A gap smaller than one standard deviation is not a finding.

**Separate random streams for new features.** The v3 realism switches draw from their own random stream. Otherwise adding a feature would change every earlier random sequence and the v1 results could no longer be compared.

## 4. Metrics

| Metric | Definition |
|---|---|
| Wait | from creation until **someone first starts** working on it |
| P90 wait | 90% of tickets wait no longer than this |
| SLA breach rate | share of tickets whose wait exceeds the SLA (Sev A 60, B 240, C 480 working minutes) |
| Resolution time | from creation to final resolution |
| Reassignment rate | share of tickets handed on at least once |
| Average skill of final handler | the true skill, in the true category, of whoever resolved it |
| Team hours used | all time actually spent, including abandoned partial work |
| Workload Gini | 0 = everyone worked the same hours, 1 = one person did everything |
| Busiest / average | the busiest person's hours as a multiple of the mean |
| Outcome cost per ticket (v3) | wait × 0.5 × tier + breach penalty × tier + engineer time actually spent, in minutes |

## 5. v1 experiments

`python -m ticket_router simulate` (about 30 seconds).

### Five strategies at 90 tickets per day

| Strategy | P90 wait (min) | SLA breach | Reassignment | Mean resolution (min) | Team hours |
|---|---|---|---|---|---|
| **weighted** | **190** | **3.8%** | **3.2%** | **189** | 1,810 |
| skill_only | 1,392 | 24.5% | 3.2% | 503 | 1,755 |
| least_loaded | 1,011 | 29.7% | 34.3% | 649 | 2,861 |
| round_robin | 1,946 | 36.7% | 35.4% | 1,002 | 2,954 |
| random | 2,186 | 38.6% | 35.2% | 1,092 | 2,952 |

- **Load only or taking turns**: a third of tickets go to the wrong person, the team spends about 60% more hours, and queues grow.
- **Skill only**: almost no hand-offs and even the fewest hours, but the top experts are overloaded and everything queues behind them.
- **Weighted**: few hand-offs and work spread across people who are qualified *and* available.

### Stress test (70 / 90 / 110 tickets per day)

The busier the team, the wider the gap, because wrong assignments burn capacity. At 110 tickets per day the weighted router breaches 13.3% of SLAs; the other strategies breach 37–52%.

### Weight sensitivity

Same tickets, five weight sets:

| Weight set | P90 wait | Avg skill of final handler | Workload Gini |
|---|---|---|---|
| default | 190 | 0.82 | 0.19 |
| skill_heavy (skill 0.70) | 440 | 0.85 | 0.25 |
| wait_heavy (wait 0.60) | 98 | 0.79 | 0.16 |
| no_fairness | 374 | 0.81 | 0.25 |
| speed_heavy (speed 0.30) | 421 | 0.83 | 0.27 |

There is no optimal weight set, only trade-offs between speed and quality, which are business decisions. `speed_heavy` produces the least even workload, confirming the incentive concern in [`design-decisions.md`](design-decisions.md) (D4).

## 6. v3: a more realistic world

v3 adds switches under `realism` in `config/default.yaml`. The v1 and v2 experiments leave them off, so their numbers do not change.

| Factor | Setting |
|---|---|
| Wrong skill matrix | true skill = matrix ± about 0.2 (the router never sees the truth) |
| Two issues in one ticket | 15% of tickets |
| Context switching | +8% handling time per open ticket in another area |
| Complexity hint | visible as low / medium / high, wrong 20% of the time |
| Upset or repeat customers | 8% of tickets; more likely to demand a new engineer if handled below skill 0.6 |
| End-of-day interruption | work cut off at the end of a shift costs 20% of the remaining time extra |
| Customer tiers | standard 70% / premium 25% / strategic 5%; breach cost ×1 / ×1.5 / ×2.5 |

### Four strategies in the realistic world

| Strategy | Outcome cost per ticket | P90 wait | Breach rate (tier-weighted) | Sev A breach |
|---|---|---|---|---|
| weighted (v1) | 264 | 500 | 12.3% | 11.0% |
| **expected cost** | **217** | **285** | 7.2% | 9.5% |
| expected cost + learning | 218 | 299 | 7.1% | 9.5% |
| batch pull + learning | 224 | 284 | **4.7%** | 10.8% |

Outcome cost uses the same prices as the expected-cost engine, so it favours that engine by construction; the raw wait and breach columns are shown next to it for that reason. In the simple v1 world the expected-cost engine is also better (outcome cost 154 vs 170, P90 wait 99 vs 190), so it does not only win in the world it was designed for.

### Ablation

Switch off one component at a time and keep everything else fixed. Two things make the result trustworthy:

1. **Paired comparison.** Under the same seed, the full engine and the engine without one component face identical tickets and events, so results are subtracted seed by seed and most noise cancels.
2. **Confidence intervals.** The 10 paired differences give a 95% interval; only an interval that excludes zero shows a real effect.

![ablation](../reports/figures/v3_ablation.png)

With 10 seeds, **only the customer-waiting cost is clearly significant on its own** (removing it adds 17.7 minutes per ticket, ±15.2). Every other component changes less than the noise when removed alone. How to read that:

- **Not significant is not the same as useless.** More seeds or a stronger scenario would be needed to see them.
- **Some components protect what the simulator does not model.** Fatigue and growth protect people's long-term state (burnout, attrition, skill growth). The simulator has none of that, so it can only show their cost. Keeping them is a deliberate value choice and is stated as one.
- **Some components overlap.** Breach risk and waiting cost both price waiting; remove one and the other covers for it.

### Learning and the reserve-price sweep

See [`routing-engine.md`](routing-engine.md): learning cuts the hand-off-risk error from 0.11 to 0.04 without changing outcomes much, and reserving capacity for Sev A is rejected by a price sweep.

## 7. Reading the reports

1. Compare relative gaps, not absolute numbers.
2. Look at the standard deviations.
3. Every number should have an explanation, e.g. why `skill_only` uses the fewest hours yet has the longest waits.
