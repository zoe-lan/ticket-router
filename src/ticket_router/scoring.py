"""The scoring engine: the heart of v1.

Two steps, like a hiring process:
  1. Hard filters (must-haves). Fail one and you are out:
       - out of office today
       - does not speak the ticket's language
       - skill below the minimum for this severity
       - projected wait would already break the SLA
  2. Weighted score (nice-to-haves) for everyone still in:
       score = sum(weight_i * component_i) / sum(weight_i), every component in 0..1

If NOBODY passes the hard filters we relax them one at a time (capacity first,
then skill, then language - never OOF) and flag the decision for TA review.

Every decision keeps its full score breakdown so we can explain it to a human.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from .models import Engineer, Ticket
from .state import TeamState
from .taxonomy import CATEGORIES, SEVERITY_SLA_MINUTES


@dataclass
class Weights:
    skill: float = 0.40  # how well their skill matrix matches the ticket category
    wait: float = 0.30  # how soon they can start (from projected wait vs SLA)
    fairness: float = 0.15  # spread work evenly over the last 2 days
    continuity: float = 0.15  # they served this customer recently
    speed: float = 0.0  # historically faster than the team on this category (off by default, see docs)

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


@dataclass
class Constraints:
    min_skill: float = 0.30
    min_skill_sev_a: float = 0.60  # urgent tickets need a real expert
    max_wait_sla_fraction: float = 1.0  # exclude if projected wait > SLA * this
    require_language: bool = True


@dataclass
class ConfidencePolicy:
    """When is a decision "obviously right" vs "a human should glance at it"?"""

    min_top_score: float = 0.55
    min_margin: float = 0.0  # set > 0 to also flag near-ties between #1 and #2


@dataclass
class CandidateScore:
    engineer_id: str
    total: float
    components: dict[str, float]
    projected_wait: float
    expected_minutes: float


@dataclass
class AssignmentDecision:
    ticket_id: str
    engineer_id: Optional[str]
    strategy: str
    total_score: Optional[float] = None
    confidence: str = "high"  # "high" | "low"
    needs_review: bool = False
    relaxed: list[str] = field(default_factory=list)
    candidates: list[CandidateScore] = field(default_factory=list)  # best first
    excluded: dict[str, str] = field(default_factory=dict)  # engineer_id -> reason
    note: str = ""


# (name, test) pairs; a test returns True when the engineer PASSES.
FilterFn = Callable[[Engineer, Ticket, TeamState, float], bool]


class ScoringEngine:
    RELAX_ORDER = ("capacity", "skill", "language")  # OOF is never relaxed

    def __init__(
        self,
        weights: Optional[Weights] = None,
        constraints: Optional[Constraints] = None,
        confidence: Optional[ConfidencePolicy] = None,
    ) -> None:
        self.weights = weights or Weights()
        self.constraints = constraints or Constraints()
        self.confidence = confidence or ConfidencePolicy()

    # ------------------------------------------------------------ filters
    def _filters(self) -> list[tuple[str, FilterFn]]:
        c = self.constraints

        def language(e: Engineer, t: Ticket, s: TeamState, now: float) -> bool:
            return (not c.require_language) or e.speaks(t.language)

        def skill(e: Engineer, t: Ticket, s: TeamState, now: float) -> bool:
            need = c.min_skill_sev_a if t.severity == "A" else c.min_skill
            return e.skill(t.category) >= need

        def capacity(e: Engineer, t: Ticket, s: TeamState, now: float) -> bool:
            limit = SEVERITY_SLA_MINUTES[t.severity] * c.max_wait_sla_fraction
            return s.projected_wait(e.id, t.severity, now) <= limit

        return [("language", language), ("skill", skill), ("capacity", capacity)]

    _REASONS = {
        "oof": "out of office today",
        "language": "does not speak the ticket language",
        "skill": "skill below the minimum for this severity",
        "capacity": "projected wait would break the SLA",
        "excluded": "already tried on this ticket",
    }

    # ------------------------------------------------------------ scoring
    def score(self, e: Engineer, t: Ticket, s: TeamState, now: float) -> CandidateScore:
        sla = SEVERITY_SLA_MINUTES[t.severity]
        wait = s.projected_wait(e.id, t.severity, now)
        expected = s.expected_minutes(e.id, t)

        team_avg = s.team_average_recent_workload(now)
        mine = s.recent_workload(e.id, now)
        ratio = mine / team_avg if team_avg > 0 else 0.0

        if t.category is None:
            speed = 0.5
        else:
            ref = s.stats.team_reference(t.category, t.severity)
            speed = _clip(ref / expected - 0.5)  # 1.0x team speed -> 0.5, 1.5x faster -> 1.0

        components = {
            "skill": e.skill(t.category),
            "wait": 1.0 - min(wait / sla, 1.0),
            "fairness": _clip(2.0 - ratio),  # <= average -> 1.0, double the average -> 0.0
            "continuity": 1.0 if s.served_customer_recently(e.id, t.customer_id, now) else 0.0,
            "speed": speed,
        }
        w = self.weights.as_dict()
        total_w = sum(w.values())
        total = sum(w[k] * components[k] for k in components) / total_w if total_w > 0 else 0.0
        return CandidateScore(e.id, round(total, 4), {k: round(v, 3) for k, v in components.items()}, wait, expected)

    # ------------------------------------------------------------ decision
    def decide(self, t: Ticket, s: TeamState, now: float, exclude: frozenset[str] | set[str] = frozenset()) -> AssignmentDecision:
        if t.category is None:
            return AssignmentDecision(
                t.id, None, "weighted", confidence="low", needs_review=True,
                note="category unknown: send to TA for manual triage",
            )

        excluded: dict[str, str] = {}
        pool: list[Engineer] = []
        for e in s.engineers.values():
            if e.id in exclude:
                excluded[e.id] = self._REASONS["excluded"]
            elif not s.is_available(e.id, now):
                excluded[e.id] = self._REASONS["oof"]
            else:
                pool.append(e)
        if not pool:  # everyone tried or away: fall back to anyone not yet tried
            pool = [e for e in s.engineers.values() if e.id not in exclude] or list(s.engineers.values())

        filters = self._filters()
        # Remember the first filter each engineer fails, for the explanation.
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

        scored = sorted((self.score(e, t, s, now) for e in candidates), key=lambda c: (-c.total, c.engineer_id))
        best = scored[0]
        margin = best.total - scored[1].total if len(scored) > 1 else 1.0
        confident = (not relaxed) and best.total >= self.confidence.min_top_score and margin >= self.confidence.min_margin
        for c in scored:
            excluded.pop(c.engineer_id, None)
        note = f"relaxed constraints: {', '.join(relaxed)}" if relaxed else ""
        return AssignmentDecision(
            ticket_id=t.id,
            engineer_id=best.engineer_id,
            strategy="weighted",
            total_score=best.total,
            confidence="high" if confident else "low",
            needs_review=not confident,
            relaxed=relaxed,
            candidates=scored,
            excluded=excluded,
            note=note,
        )


def explain(decision: AssignmentDecision, ticket: Ticket, team: TeamState) -> list[str]:
    """Turn the score breakdown into short, human-readable reasons (used in the email)."""
    if decision.engineer_id is None or not decision.candidates:
        return [decision.note or "No automatic decision."]
    best = decision.candidates[0]
    comp = best.components
    cat = CATEGORIES[ticket.category].name_en if ticket.category else "unknown"
    sla = SEVERITY_SLA_MINUTES[ticket.severity]
    lines = [
        f"Skill match for {cat}: {comp['skill']:.2f} (from the team skill matrix)",
        (f"Can start right away (SLA for Sev {ticket.severity}: start within {sla:.0f} min)" if best.projected_wait < 1
         else f"Can start in about {best.projected_wait:.0f} min (SLA for Sev {ticket.severity}: start within {sla:.0f} min)"),
        f"Recent workload score: {comp['fairness']:.2f} (1.0 = at or below team average over the last 2 days)",
    ]
    if comp["continuity"] >= 1.0:
        lines.append("You worked with this customer recently, so you already have context")
    if len(decision.candidates) > 1:
        runner = decision.candidates[1]
        lines.append(
            f"Runner-up: {team.engineers[runner.engineer_id].name} "
            f"(score {runner.total:.2f} vs yours {best.total:.2f})"
        )
    if decision.relaxed:
        lines.append(f"Note: no one met every rule, so these were relaxed: {', '.join(decision.relaxed)}")
    return lines


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))
