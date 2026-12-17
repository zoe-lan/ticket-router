"""Discrete-event simulation of a support team (SimPy).

Think of it as a "flight simulator" for the assignment policy: we replay 10 working
days of tickets against a virtual team and measure what happens. Time only jumps
from one event to the next (ticket arrives, work starts, work ends), so 10 days take
well under a second to simulate.

What the simulator models (and what it deliberately simplifies) is written up in
docs/simulation.md. The v3 "realistic world" switches are explained there too.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np
import simpy

from .config import SimConfig
from .data_gen import SimTicket, generate_oof, generate_tickets
from .models import Engineer, TicketRecord
from .state import TeamState
from .strategies import Strategy
from .taxonomy import (
    CATEGORIES,
    CATEGORY_CODES,
    MINUTES_PER_DAY,
    SEVERITY_DURATION_MULTIPLIER,
    SEVERITY_PRIORITY,
    SEVERITY_SLA_MINUTES,
)

MAX_ESCALATIONS = 3  # after 3 hand-offs, whoever has it finishes it

# A "category noise" function lets v2 plug in a classifier's mistakes:
# given the true category and an RNG, it returns what the router SEES (or None = unknown).
CategoryNoise = Callable[[str, random.Random], Optional[str]]


@dataclass
class SimResult:
    strategy: str
    seed: int
    records: list[TicketRecord]
    busy_minutes: dict[str, float]
    review_flags: int
    skill_error: dict[str, float] = field(default_factory=dict)


def true_skill_table(team: list[Engineer], cfg: SimConfig, seed: int) -> dict[tuple[str, str], float]:
    """HIDDEN real skill. With skill_noise_sd > 0 the skill matrix is wrong, as in real life."""
    rng = random.Random(seed * 7_919 + 3)
    out = {}
    for e in team:
        for c in CATEGORY_CODES:
            noise = rng.gauss(0.0, cfg.skill_noise_sd) if cfg.skill_noise_sd > 0 else 0.0
            out[(e.id, c)] = min(max(e.skill(c) + noise, 0.0), 1.0)
    return out


def true_duration(engineer: Engineer, st: SimTicket, skill: Optional[float] = None) -> float:
    """How long the work really takes (hidden from the router)."""
    t = st.ticket
    skill = engineer.skill(t.true_category) if skill is None else skill
    skill_factor = 1.6 - 0.8 * skill  # expert (1.0) -> 0.8x, novice (0.0) -> 1.6x
    return (
        CATEGORIES[t.true_category].base_minutes
        * SEVERITY_DURATION_MULTIPLIER[t.severity]
        * t.complexity
        * engineer.speed
        * skill_factor
        * st.duration_noise
    )


def escalation_probability(skill: float, cfg: SimConfig) -> float:
    """Chance the engineer realises they can't solve it and hands it back."""
    thr = cfg.escalation_skill_threshold
    base = cfg.escalation_base_probability  # even experts sometimes need to hand a ticket on
    if skill >= thr:
        return base
    return base + (cfg.escalation_max_probability - base) * (thr - skill) / thr


def run_simulation(
    team: list[Engineer],
    strategy: Strategy,
    cfg: SimConfig,
    seed: int,
    category_noise: Optional[CategoryNoise] = None,
) -> SimResult:
    env = simpy.Environment()
    tickets = generate_tickets(cfg, seed)
    oof = generate_oof(team, cfg.days, cfg.oof_probability, seed)
    state = TeamState(team, oof_days=oof)
    resources = {e.id: simpy.PriorityResource(env, capacity=e.max_concurrent) for e in team}
    true_skill = true_skill_table(team, cfg, seed)
    busy: dict[str, float] = {e.id: 0.0 for e in team}
    records: list[TicketRecord] = []
    review_flags = 0
    noise_rng = random.Random(seed * 31 + 7)
    batch_mode = getattr(strategy, "batch", False)
    central: list = []  # batch_pull: tickets waiting in the shared queue
    slot_freed = [env.event()]  # batch_pull: wakes the dispatcher early when someone frees up

    def notify_free() -> None:
        if not slot_freed[0].triggered:
            slot_freed[0].succeed()

    def effective_true_skill(e: Engineer, st: SimTicket) -> float:
        t = st.ticket
        s = true_skill[(e.id, t.true_category)]
        if t.true_secondary:
            s = 0.7 * s + 0.3 * true_skill[(e.id, t.true_secondary)]
        return s

    def handle(st: SimTicket):
        nonlocal review_flags
        t = st.ticket
        rec = TicketRecord(t.id, t.severity, t.true_category, t.created_at, customer_tier=t.customer_tier)
        records.append(rec)
        yield env.timeout(t.created_at - env.now)

        if category_noise is not None:
            t.category = category_noise(t.true_category, noise_rng)
        if t.category is None:  # classifier abstained: a TA triages by hand
            rec.ta_triaged = True
            rec.needs_review = True
            yield env.timeout(cfg.ta_triage_minutes)
            t.category = t.true_category

        tried: set[str] = set()
        while True:
            if batch_mode and t.severity != "A":
                # Pull: wait in the shared queue until the dispatcher matches us to a free slot.
                assigned = env.event()
                central.append((st, tried, assigned))
                notify_free()
                eng_id = yield assigned
            else:
                decision = strategy.decide(t, state, env.now, frozenset(tried))
                if decision.needs_review:
                    rec.needs_review = True
                    review_flags += 1
                eng_id = decision.engineer_id
                state.on_assigned(eng_id, t, env.now)
            engineer = state.engineers[eng_id]
            rec.assignees.append(eng_id)
            if t.severity == "C" and t.category in engineer.learning_goals:
                rec.growth = True

            with resources[eng_id].request(priority=SEVERITY_PRIORITY[t.severity]) as req:
                yield req
                back = state.next_available_time(eng_id, env.now)
                if back > env.now:  # they are on leave: the ticket waits for them
                    yield env.timeout(back - env.now)
                others = len(state.open_categories(eng_id) - {t.category})
                state.on_started(eng_id, t.id, env.now)
                if rec.first_start_at is None:
                    rec.first_start_at = env.now

                skill = effective_true_skill(engineer, st)
                duration = true_duration(engineer, st, skill) * (1 + cfg.context_switch_penalty * min(others, 3))
                left_today = MINUTES_PER_DAY - (env.now % MINUTES_PER_DAY)
                if duration > left_today and cfg.overnight_resume_penalty > 0:
                    rec.overnight = True
                    duration += (duration - left_today) * cfg.overnight_resume_penalty
                k = rec.escalations
                p_esc = escalation_probability(skill, cfg)
                if t.escalation_risk and skill < 0.6:
                    p_esc = min(p_esc + 0.15, 0.95)  # upset customer asks for "someone senior"
                if k < MAX_ESCALATIONS and st.escalation_draws[k] < p_esc:
                    worked = duration * st.escalation_fractions[k]
                    yield env.timeout(worked)
                    busy[eng_id] += worked
                    state.on_released(eng_id, t.id, env.now, worked, t.true_category)
                    rec.escalations += 1
                    tried.add(eng_id)
                    t.category = t.true_category  # the engineer corrects the category when handing back
                    notify_free()
                    continue

                yield env.timeout(duration)
                busy[eng_id] += duration
                state.on_finished(eng_id, t.id, env.now, duration, t.true_category, t.severity, t.customer_id)
                rec.resolved_at = env.now
                rec.final_skill = skill
                notify_free()
                return

    def dispatcher():
        """batch_pull: every few minutes (or when a slot frees), match waiting tickets to free slots."""
        nonlocal review_flags
        interval = getattr(strategy, "interval", 15.0)
        max_wait_frac = getattr(strategy, "max_wait_fraction", 0.5)
        while True:
            slot_freed[0] = env.event()
            yield env.any_of([env.timeout(interval), slot_freed[0]])
            if not central:
                if all(r.resolved_at is not None for r in records) and len(records) == len(tickets):
                    return
                continue
            pending = list(central)
            central.clear()
            assignments, leftover = strategy.match(pending, state, env.now)
            for (st, tried, ev), eng_id in assignments:
                state.on_assigned(eng_id, st.ticket, env.now)
                ev.succeed(eng_id)
            for st, tried, ev in leftover:
                waited = env.now - st.ticket.created_at
                if waited > max_wait_frac * SEVERITY_SLA_MINUTES[st.ticket.severity]:
                    d = strategy.engine.decide(st.ticket, state, env.now, frozenset(tried))  # push as a fallback
                    if d.needs_review:
                        review_flags += 1
                    state.on_assigned(d.engineer_id, st.ticket, env.now)
                    ev.succeed(d.engineer_id)
                else:
                    central.append((st, tried, ev))

    for st in tickets:
        env.process(handle(st))
    if batch_mode:
        env.process(dispatcher())
    env.run(until=(cfg.days + 60) * MINUTES_PER_DAY)

    # How well does the router know each person's REAL hand-off risk? Compare the
    # skill-matrix prior and the learned estimate with the simulator's hidden truth.
    errors = {"declared": [], "learned": []}
    for e in team:
        for c in CATEGORY_CODES:
            if state.beliefs.observations(e.id, c) >= 3:
                truth = 1.0 - escalation_probability(true_skill[(e.id, c)], cfg)
                errors["declared"].append(abs(state.beliefs.prior_success(e.id, c) - truth))
                errors["learned"].append(abs(state.beliefs.success(e.id, c) - truth))
    skill_error = {k: float(np.mean(v)) if v else 0.0 for k, v in errors.items()}
    return SimResult(strategy.name, seed, records, busy, review_flags, skill_error)


# ---------------------------------------------------------------- metrics
def gini(values: list[float]) -> float:
    """0 = perfectly equal workload, 1 = one person does everything."""
    x = np.sort(np.asarray(values, dtype=float))
    if x.sum() == 0:
        return 0.0
    n = len(x)
    return float((2 * np.arange(1, n + 1) - n - 1).dot(x) / (n * x.sum()))


TIER_WEIGHT = {"standard": 1.0, "premium": 1.5, "strategic": 2.5}
# Used only to SCORE outcomes after the fact (same values as the config defaults).
OUTCOME_BREACH_PENALTY = {"A": 600.0, "B": 240.0, "C": 120.0}
OUTCOME_WAIT_COST = 0.5


def outcome_cost_per_ticket(recs: list[TicketRecord], busy_minutes: float) -> float:
    """One business number per run, in working minutes per ticket, measured on what ACTUALLY happened:
    customer waiting (x tier) + missed SLAs (x penalty x tier) + engineer time actually spent."""
    total = busy_minutes
    for r in recs:
        w = r.first_start_at - r.created_at
        tier = TIER_WEIGHT.get(r.customer_tier, 1.0)
        total += OUTCOME_WAIT_COST * w * tier
        if w > SEVERITY_SLA_MINUTES[r.severity]:
            total += OUTCOME_BREACH_PENALTY[r.severity] * tier
    return total / max(len(recs), 1)


def compute_metrics(result: SimResult) -> dict[str, float]:
    recs = [r for r in result.records if r.resolved_at is not None]
    waits = np.array([r.first_start_at - r.created_at for r in recs])
    resolution = np.array([r.resolved_at - r.created_at for r in recs])
    breach = np.array([w > SEVERITY_SLA_MINUTES[r.severity] for r, w in zip(recs, waits)])
    sev_a = np.array([r.severity == "A" for r in recs])
    tier_w = np.array([TIER_WEIGHT.get(r.customer_tier, 1.0) for r in recs])
    busy = list(result.busy_minutes.values())
    return {
        "tickets": float(len(recs)),
        "unresolved": float(len(result.records) - len(recs)),
        "wait_mean": float(waits.mean()),
        "wait_p50": float(np.percentile(waits, 50)),
        "wait_p90": float(np.percentile(waits, 90)),
        "sla_breach_rate": float(breach.mean()),
        "sla_breach_rate_sev_a": float(breach[sev_a].mean()) if sev_a.any() else 0.0,
        "weighted_breach_rate": float((breach * tier_w).sum() / tier_w.sum()),
        "resolution_mean": float(resolution.mean()),
        "resolution_p90": float(np.percentile(resolution, 90)),
        "reassign_rate": float(np.mean([r.escalations > 0 for r in recs])),
        "avg_final_skill": float(np.mean([r.final_skill for r in recs])),
        "workload_gini": gini(busy),
        "workload_max_over_mean": float(max(busy) / (sum(busy) / len(busy))),
        "total_busy_hours": float(sum(busy) / 60),
        "review_rate": float(np.mean([r.needs_review for r in recs])),
        "ta_triage_rate": float(np.mean([r.ta_triaged for r in recs])),
        "overnight_rate": float(np.mean([r.overnight for r in recs])),
        "growth_tickets": float(sum(r.growth for r in recs)),
        "outcome_cost_per_ticket": outcome_cost_per_ticket(recs, sum(busy)),
        "skill_error_declared": result.skill_error.get("declared", 0.0),
        "skill_error_learned": result.skill_error.get("learned", 0.0),
    }
