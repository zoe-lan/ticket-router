"""Assignment strategies: four simple baselines plus our weighted engine.

Why baselines? "Our system is better" means nothing without "better than what".
Each baseline is the simplest rule that uses ONE kind of information:

    random        - ignores everything except who is on leave
    round_robin   - takes turns (what many teams do by hand)
    least_loaded  - only looks at workload
    skill_only    - only looks at expertise ("give it to the best person")
    weighted      - the scoring engine: hard filters + weighted score
"""

from __future__ import annotations

import random
from typing import Protocol

from .models import Ticket
from .scoring import AssignmentDecision, ScoringEngine
from .state import TeamState


class Strategy(Protocol):
    name: str

    def decide(self, ticket: Ticket, team: TeamState, now: float, exclude: frozenset[str] | set[str] = ...) -> AssignmentDecision: ...


def _on_duty(team: TeamState, now: float, exclude) -> list[str]:
    ids = [e for e in team.engineers if e not in exclude and team.is_available(e, now)]
    return ids or [e for e in team.engineers if e not in exclude] or list(team.engineers)


class RandomStrategy:
    name = "random"

    def __init__(self, seed: int = 0) -> None:
        self.rng = random.Random(seed)

    def decide(self, ticket, team, now, exclude=frozenset()):
        return AssignmentDecision(ticket.id, self.rng.choice(_on_duty(team, now, exclude)), self.name)


class RoundRobinStrategy:
    name = "round_robin"

    def __init__(self) -> None:
        self._next = 0

    def decide(self, ticket, team, now, exclude=frozenset()):
        order = list(team.engineers)
        allowed = set(_on_duty(team, now, exclude))
        for _ in range(len(order)):
            e_id = order[self._next % len(order)]
            self._next += 1
            if e_id in allowed:
                return AssignmentDecision(ticket.id, e_id, self.name)
        return AssignmentDecision(ticket.id, order[0], self.name)  # unreachable in practice


def _language_ok(team: TeamState, ids: list[str], ticket: Ticket) -> list[str]:
    ok = [e for e in ids if team.engineers[e].speaks(ticket.language)]
    return ok or ids


class LeastLoadedStrategy:
    name = "least_loaded"

    def decide(self, ticket, team, now, exclude=frozenset()):
        ids = _language_ok(team, _on_duty(team, now, exclude), ticket)
        best = min(ids, key=lambda e: (team.load_ratio(e), e))
        return AssignmentDecision(ticket.id, best, self.name)


class SkillOnlyStrategy:
    name = "skill_only"

    def decide(self, ticket, team, now, exclude=frozenset()):
        ids = _language_ok(team, _on_duty(team, now, exclude), ticket)
        # max() keeps the first of equal values, so ties go to the earlier engineer in team order
        best = max(ids, key=lambda e: team.engineers[e].skill(ticket.category))
        return AssignmentDecision(ticket.id, best, self.name)


class WeightedStrategy:
    name = "weighted"

    def __init__(self, engine: ScoringEngine | None = None, name: str = "weighted") -> None:
        self.engine = engine or ScoringEngine()
        self.name = name

    def decide(self, ticket, team, now, exclude=frozenset()):
        d = self.engine.decide(ticket, team, now, exclude)
        d.strategy = self.name
        return d


BASELINE_NAMES = ("random", "round_robin", "least_loaded", "skill_only")


def make_strategy(name: str, seed: int = 0, engine: ScoringEngine | None = None) -> Strategy:
    if name == "random":
        return RandomStrategy(seed)
    if name == "round_robin":
        return RoundRobinStrategy()
    if name == "least_loaded":
        return LeastLoadedStrategy()
    if name == "skill_only":
        return SkillOnlyStrategy()
    if name == "weighted" or name.startswith("weighted"):
        return WeightedStrategy(engine, name=name)
    if name.startswith("batch_pull"):
        return BatchPullStrategy(engine, name=name)
    if name.startswith("expected_cost"):
        return ExpectedCostStrategy(engine, name=name)
    raise ValueError(f"unknown strategy {name!r}")


class ExpectedCostStrategy:
    """v3: push each ticket to the candidate with the lowest expected cost (cost_model.py)."""

    def __init__(self, engine, name: str = "expected_cost") -> None:
        self.engine = engine
        self.name = name

    def decide(self, ticket, team, now, exclude=frozenset()):
        d = self.engine.decide(ticket, team, now, exclude)
        d.strategy = self.name
        return d


class BatchPullStrategy(ExpectedCostStrategy):
    """v3: tickets wait in a shared queue; every few minutes free slots are matched globally.

    Two decisions are separated on purpose:
      1. WHO goes first: the most urgent tickets (severity, then share of SLA already used).
      2. WHO gets WHICH slot: solved together as an assignment problem (Hungarian
         algorithm, scipy.optimize.linear_sum_assignment) on the expected-cost matrix.
    Sev A tickets skip the queue and are pushed immediately.
    """

    batch = True

    def __init__(self, engine, interval: float = 15.0, max_wait_fraction: float = 0.5, name: str = "batch_pull") -> None:
        super().__init__(engine, name)
        self.interval = interval
        self.max_wait_fraction = max_wait_fraction

    def match(self, pending, team, now):
        import numpy as np
        from scipy.optimize import linear_sum_assignment

        from .taxonomy import SEVERITY_PRIORITY, SEVERITY_SLA_MINUTES

        slots = [e for e in team.engineers if team.is_available(e, now) for _ in range(team.free_slots(e))]
        if not slots or not pending:
            return [], list(pending)

        def urgency(item):
            t = item[0].ticket
            return (SEVERITY_PRIORITY[t.severity], -(now - t.created_at) / SEVERITY_SLA_MINUTES[t.severity])

        ordered = sorted(pending, key=urgency)
        chosen, rest = ordered[: len(slots)], ordered[len(slots):]
        filters = [f for n, f in self.engine._filters() if n != "capacity"]
        big = 1e9
        cost = np.full((len(chosen), len(slots)), big)
        cache: dict[tuple[str, str], float] = {}
        for i, (st, tried, _) in enumerate(chosen):
            t = st.ticket
            for j, e_id in enumerate(slots):
                key = (t.id, e_id)
                if key not in cache:
                    e = team.engineers[e_id]
                    ok = e_id not in tried and all(f(e, t, team, now) for f in filters)
                    cache[key] = self.engine.score(e, t, team, now).total if ok else big
                cost[i, j] = cache[key]
        rows, cols = linear_sum_assignment(cost)
        assigned, used = [], set()
        for i, j in zip(rows, cols):
            if cost[i, j] < big:
                assigned.append((chosen[i], slots[j]))
                used.add(i)
        leftover = [chosen[i] for i in range(len(chosen)) if i not in used] + rest
        return assigned, leftover
