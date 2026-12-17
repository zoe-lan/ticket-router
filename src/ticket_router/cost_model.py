"""v3: the expected-cost engine.

v1 adds up 0..1 scores with hand-picked weights ("0.40 skill + 0.30 wait ...").
That works, but nobody can say what "0.40" means. Here every candidate is priced
in ONE unit, working minutes, and the cheapest candidate wins:

    expected cost =  handling time                       (team time spent)
                   + wait x cost of delay x tier          (every minute the customer waits)
                   + P(breach)  x breach penalty x tier   (customer waits too long)
                   + P(hand-off) x rework                 (wrong person, starts over)
                   + overnight spill                      (work cut by the end of the shift)
                   + reserve                              (blocks the last Sev A expert slot)
                   + fairness + context switching + fatigue + escalation risk
                   - growth bonus                         (practice ticket for a learner)

Every term has a number you can argue about in business language ("one missed
Sev B SLA is worth about 4 hours of engineer time"), and docs/routing-engine.md explains each one.
The hard filters are the same as v1 (out of office, language, minimum skill, SLA).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from .models import Engineer, Ticket
from .scoring import AssignmentDecision, CandidateScore, ConfidencePolicy, Constraints, ScoringEngine, Weights
from .state import TeamState
from .taxonomy import CATEGORIES, SEVERITY_SLA_MINUTES

ALL_COMPONENTS = (
    "handling", "wait", "breach", "rework", "overnight", "reserve", "fairness",
    "context", "fatigue", "escalation_risk", "growth",
)


@dataclass
class CostParams:
    breach_penalty: dict[str, float] = field(default_factory=lambda: {"A": 600, "B": 240, "C": 120})
    tier_multiplier: dict[str, float] = field(default_factory=lambda: {"standard": 1.0, "premium": 1.5, "strategic": 2.5})
    breach_softness: float = 0.25
    wait_cost_per_minute: float = 0.5  # cost of delay: every minute a customer waits matters, not only SLA breaches
    rework_factor: float = 0.5
    reassign_extra_wait: float = 60
    complexity_multiplier: dict[str, float] = field(default_factory=lambda: {"low": 0.7, "medium": 1.0, "high": 1.5})
    complexity_failure_exponent: dict[str, float] = field(default_factory=lambda: {"low": 0.7, "medium": 1.0, "high": 1.6})
    secondary_weight: float = 0.3
    overnight_weight: float = 0.3
    reserve_cost: float = 0.0  # expected damage if a Sev A arrives and no expert slot is free (off by default, see v3 report)
    reserve_min_skill: float = 0.6
    sev_a_per_day: float = 9.0  # forecast of Sev A arrivals (here: 90 tickets/day x 10%)
    fairness_weight: float = 0.3
    context_switch_minutes: float = 10
    fatigue_minutes: float = 30
    escalation_risk_penalty: float = 30
    growth_bonus: float = 20
    learning: bool = True
    prior_strength: float = 6
    review_breach_probability: float = 0.5
    review_failure_probability: float = 0.35
    review_low_confidence: float = 0.6  # classifier confidence below this -> exception
    disabled: tuple[str, ...] = ()  # components switched off (used by the ablation study)

    @classmethod
    def from_config(cls, raw: dict, **overrides) -> "CostParams":
        known = {k: v for k, v in (raw or {}).items() if k in cls.__dataclass_fields__}
        known.update(overrides)
        return cls(**known)


class ExpectedCostEngine(ScoringEngine):
    """Same hard filters and relaxation as v1; candidates ranked by expected cost (lower is better)."""

    def __init__(
        self,
        params: Optional[CostParams] = None,
        constraints: Optional[Constraints] = None,
        confidence: Optional[ConfidencePolicy] = None,
    ) -> None:
        super().__init__(Weights(), constraints, confidence)
        self.params = params or CostParams()

    # ---------------------------------------------------------------- helpers
    def success_probability(self, e: Engineer, t: Ticket, s: TeamState) -> float:
        """P(this person solves it without handing it on), before complexity."""
        p = self.params
        get = s.beliefs.success if p.learning else s.beliefs.prior_success
        prob = get(e.id, t.category)
        if t.secondary_category and t.secondary_category != t.category:
            w = p.secondary_weight
            prob = (1 - w) * prob + w * get(e.id, t.secondary_category)
        return prob

    def failure_probability(self, e: Engineer, t: Ticket, s: TeamState) -> float:
        k = self.params.complexity_failure_exponent.get(t.complexity_level or "medium", 1.0)
        if "complexity" in self.params.disabled:
            k = 1.0
        return 1.0 - self.success_probability(e, t, s) ** k

    @staticmethod
    def effective_skill(e: Engineer, category: Optional[str], s: TeamState) -> float:
        """Capability thresholds (Sev A reserve, upset customers) use the skill matrix.
        What we LEARN from outcomes enters through the hand-off probability instead."""
        return 0.0 if category is None else e.skill(category)

    def reserve_probability(self, e: Engineer, t: Ticket, s: TeamState, now: float, handling: float) -> float:
        """Chance that a Sev A ticket nobody else could take arrives while this ticket blocks e's last free slot.

        For each category where e is one of the Sev A experts and no OTHER expert has a free
        slot, a Sev A ticket of that category arrives with rate  sev_a_per_day x share / 480
        per minute. Over `handling` minutes:  P = 1 - exp(-rate x handling).
        """
        if t.severity == "A" or s.free_slots(e.id) != 1:
            return 0.0
        p = self.params
        counts = {c: len(s.stats._team.get(c, [])) for c in CATEGORIES}
        total = sum(counts.values())
        p_none = 1.0
        for cat in CATEGORIES:
            if self.effective_skill(e, cat, s) < p.reserve_min_skill:
                continue
            covered = any(
                s.free_slots(o.id) > 0
                for o in s.engineers.values()
                if o.id != e.id and s.is_available(o.id, now) and self.effective_skill(o, cat, s) >= p.reserve_min_skill
            )
            if covered:
                continue
            share = counts[cat] / total if total >= 50 else 1.0 / len(CATEGORIES)  # learned from history once there is some
            rate = p.sev_a_per_day * share / 480.0
            p_none *= math.exp(-rate * handling)
        return 1.0 - p_none

    # ---------------------------------------------------------------- the cost
    def cost_components(self, e: Engineer, t: Ticket, s: TeamState, now: float) -> tuple[dict[str, float], dict[str, float]]:
        p = self.params
        sla = SEVERITY_SLA_MINUTES[t.severity]
        tier = 1.0 if "tier" in p.disabled else p.tier_multiplier.get(t.customer_tier, 1.0)
        cmult = 1.0 if "complexity" in p.disabled else p.complexity_multiplier.get(t.complexity_level or "medium", 1.0)

        wait = s.projected_wait(e.id, t.severity, now)
        elapsed = max(now - t.created_at, 0.0)  # time the customer has already waited
        handling = s.expected_minutes(e.id, t) * cmult
        p_fail = self.failure_probability(e, t, s)
        z = (elapsed + wait - sla) / (p.breach_softness * sla)
        p_breach = 1.0 / (1.0 + math.exp(-max(min(z, 50), -50)))

        team_avg = s.team_average_recent_workload(now)
        ratio = s.recent_workload(e.id, now) / team_avg if team_avg > 0 else 0.0
        spill = max(wait + handling - s.remaining_shift(now), 0.0)
        others = len(s.open_categories(e.id) - {t.category})
        sev_a_load = s.sev_a_recent(e.id, now) if t.severity == "A" else 0
        risky = t.escalation_risk and self.effective_skill(e, t.category, s) < 0.6
        growth = (
            t.severity == "C" and not t.escalation_risk and t.category in e.learning_goals
            and p_breach < 0.1 and t.customer_tier == "standard"
        )

        c = {
            "handling": handling,
            "wait": p.wait_cost_per_minute * wait * tier,
            "breach": p_breach * p.breach_penalty[t.severity] * tier,
            "rework": p_fail * (p.rework_factor * handling + p.reassign_extra_wait * tier),
            "overnight": p.overnight_weight * spill,
            "reserve": p.reserve_cost * self.reserve_probability(e, t, s, now, handling),
            "fairness": p.fairness_weight * max(ratio - 1.0, 0.0) * handling,
            "context": p.context_switch_minutes * min(others, 3),
            "fatigue": p.fatigue_minutes * sev_a_load,
            "escalation_risk": p.escalation_risk_penalty * tier if risky else 0.0,
            "growth": -p.growth_bonus if growth else 0.0,
        }
        for name in p.disabled:
            if name in c:
                c[name] = 0.0
        info = {"wait": wait, "p_breach": p_breach, "p_fail": p_fail, "handling": handling, "spill": spill}
        return c, info

    def score(self, e: Engineer, t: Ticket, s: TeamState, now: float) -> CandidateScore:  # type: ignore[override]
        comp, info = self.cost_components(e, t, s, now)
        total = sum(comp.values())
        rounded = {k: round(v, 1) for k, v in comp.items()}
        rounded.update({"p_breach": round(info["p_breach"], 3), "p_fail": round(info["p_fail"], 3)})
        return CandidateScore(e.id, round(total, 1), rounded, info["wait"], info["handling"])

    # ---------------------------------------------------------------- decision
    def decide(self, t: Ticket, s: TeamState, now: float, exclude=frozenset()) -> AssignmentDecision:
        if t.category is None:
            return AssignmentDecision(t.id, None, "expected_cost", confidence="low", needs_review=True,
                                      note="category unknown: send to TA for manual triage")
        excluded: dict[str, str] = {}
        pool: list[Engineer] = []
        for e in s.engineers.values():
            if e.id in exclude:
                excluded[e.id] = self._REASONS["excluded"]
            elif not s.is_available(e.id, now):
                excluded[e.id] = self._REASONS["oof"]
            else:
                pool.append(e)
        if not pool:
            pool = [e for e in s.engineers.values() if e.id not in exclude] or list(s.engineers.values())
        filters = self._filters()
        for e in pool:
            for name, test in filters:
                if not test(e, t, s, now):
                    excluded[e.id] = self._REASONS[name]
                    break
        relaxed: list[str] = []
        candidates: list[Engineer] = []
        for n_relaxed in range(len(self.RELAX_ORDER) + 1):
            relaxed = list(self.RELAX_ORDER[:n_relaxed])
            active = [(n, f) for n, f in filters if n not in relaxed]
            candidates = [e for e in pool if all(f(e, t, s, now) for _, f in active)]
            if candidates:
                break
        scored = sorted((self.score(e, t, s, now) for e in candidates), key=lambda c: (c.total, c.engineer_id))
        best = scored[0]
        reasons = []
        if relaxed:
            reasons.append(f"relaxed constraints: {', '.join(relaxed)}")
        if best.components["p_breach"] >= self.params.review_breach_probability:
            reasons.append(f"even the best option will probably miss the SLA (P = {best.components['p_breach']:.0%})")
        if best.components["p_fail"] >= self.params.review_failure_probability:
            reasons.append(f"even the best option may hand it on (P = {best.components['p_fail']:.0%})")
        if t.category_confidence < self.params.review_low_confidence:
            reasons.append(f"classifier unsure about the category ({t.category_confidence:.2f})")
        for c in scored:
            excluded.pop(c.engineer_id, None)
        return AssignmentDecision(
            ticket_id=t.id, engineer_id=best.engineer_id, strategy="expected_cost", total_score=best.total,
            confidence="low" if reasons else "high", needs_review=bool(reasons), relaxed=relaxed,
            candidates=scored, excluded=excluded, note="; ".join(reasons),
        )


COMPONENT_LABELS = {
    "handling": "expected handling time",
    "wait": "customer waiting time",
    "breach": "risk of missing the SLA",
    "rework": "risk of handing it on",
    "overnight": "work spilling past the end of the shift",
    "reserve": "keeps a Sev A expert slot free",
    "fairness": "already above team-average workload",
    "context": "switching between other open topics",
    "fatigue": "recent Sev A load",
    "escalation_risk": "upset or repeat customer",
    "growth": "practice ticket for a learning goal",
}


def explain_cost(decision: AssignmentDecision, ticket: Ticket, team: TeamState) -> list[str]:
    """Human-readable reasons for an expected-cost decision (used in the email and the console)."""
    if decision.engineer_id is None or not decision.candidates:
        return [decision.note or "No automatic decision."]
    best = decision.candidates[0]
    c = best.components
    cat = CATEGORIES[ticket.category].name_en if ticket.category else "unknown"
    lines = [
        f"Lowest expected cost for this {cat} ticket: {best.total:.0f} working minutes",
        f"Can start in about {best.projected_wait:.0f} min; chance of missing the SLA {c['p_breach']:.0%}",
        f"Chance you would need to hand it on: {c['p_fail']:.0%} (learned from past outcomes)",
    ]
    big = sorted(((k, v) for k, v in c.items() if k in COMPONENT_LABELS and k != "handling" and abs(v) >= 5), key=lambda kv: -abs(kv[1]))
    for k, v in big[:3]:
        lines.append(f"{COMPONENT_LABELS[k]}: {'+' if v > 0 else ''}{v:.0f} min")
    if len(decision.candidates) > 1:
        r = decision.candidates[1]
        lines.append(f"Runner-up: {team.engineers[r.engineer_id].name} ({r.total:.0f} min vs yours {best.total:.0f})")
    if decision.note:
        lines.append(f"Flagged for TA review: {decision.note}")
    return lines
