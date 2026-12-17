"""Live team state: who is working on what, and what history says about speed.

Both the simulator and the demo update this object; the router only reads it.
"""

from __future__ import annotations

import heapq
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Optional

from .models import Engineer, Ticket
from .taxonomy import (
    CATEGORIES,
    MINUTES_PER_DAY,
    SEVERITY_DURATION_MULTIPLIER,
    SEVERITY_LOAD_WEIGHT,
    SEVERITY_PRIORITY,
    day_of,
)


class HandlingTimeStats:
    """Learns "how long does engineer X usually take on category Y" from history.

    Two tricks a beginner should know:
    1. Median, not mean: a few tickets that drag on for days would wreck a mean.
    2. Shrinkage: with only 2 samples, someone's median is mostly luck. So we blend
       their median with the team reference, weighting by sample size:
            estimate = (n * own_median + k * team_reference) / (n + k)
       With n = 0 you get the team reference; with n >> k you get their own median.

    Durations are stored "severity-normalised" (divided by the severity multiplier)
    so a Sev A sample and a Sev C sample can be compared.
    """

    def __init__(self, shrink_k: float = 5.0) -> None:
        self.shrink_k = shrink_k
        self._own: dict[tuple[str, str], list[float]] = defaultdict(list)
        self._team: dict[str, list[float]] = defaultdict(list)

    def record(self, engineer_id: str, category: str, severity: str, minutes: float) -> None:
        normalised = minutes / SEVERITY_DURATION_MULTIPLIER[severity]
        self._own[(engineer_id, category)].append(normalised)
        self._team[category].append(normalised)

    def team_reference(self, category: str, severity: str) -> float:
        prior = CATEGORIES[category].base_minutes
        samples = self._team.get(category, [])
        n = len(samples)
        ref = prior if n == 0 else (n * statistics.median(samples) + self.shrink_k * prior) / (n + self.shrink_k)
        return ref * SEVERITY_DURATION_MULTIPLIER[severity]

    def estimate(self, engineer_id: str, category: Optional[str], severity: str) -> float:
        if category is None:  # unknown category: use the average base time
            avg = statistics.mean(c.base_minutes for c in CATEGORIES.values())
            return avg * SEVERITY_DURATION_MULTIPLIER[severity]
        ref = self.team_reference(category, severity)
        samples = self._own.get((engineer_id, category), [])
        n = len(samples)
        if n == 0:
            return ref
        own = statistics.median(samples) * SEVERITY_DURATION_MULTIPLIER[severity]
        return (n * own + self.shrink_k * ref) / (n + self.shrink_k)

    def sample_count(self, engineer_id: str, category: str) -> int:
        return len(self._own.get((engineer_id, category), []))


class SkillBeliefs:
    """v3: learn each engineer's REAL skill from outcomes (Beta-Bernoulli model).

    The skill matrix is someone's opinion. Outcomes are evidence. For every
    (engineer, category) we keep a belief about "probability they solve it without
    handing it on", start it from the skill matrix, and update it after each ticket:

        prior success p0 = 0.55 + 0.43 * declared_skill      (0.1 -> 0.59, 0.9 -> 0.94)
        alpha = p0 * n0, beta = (1 - p0) * n0                 (n0 = prior_strength)
        solved   -> alpha += 1
        handed on -> beta += 1
        estimate = alpha / (alpha + beta)

    n0 says how many tickets the skill matrix is "worth". With n0 = 6, six real
    outcomes weigh as much as the matrix itself.
    """

    BASE, SLOPE = 0.55, 0.43

    def __init__(self, engineers: Iterable[Engineer], prior_strength: float = 6.0) -> None:
        self.n0 = prior_strength
        self._declared = {e.id: e for e in engineers}
        self._counts: dict[tuple[str, str], list[float]] = {}

    def prior_success(self, engineer_id: str, category: str) -> float:
        return self.BASE + self.SLOPE * self._declared[engineer_id].skill(category)

    def _ab(self, engineer_id: str, category: str) -> list[float]:
        key = (engineer_id, category)
        if key not in self._counts:
            p0 = self.prior_success(engineer_id, category)
            self._counts[key] = [p0 * self.n0, (1 - p0) * self.n0]
        return self._counts[key]

    def record(self, engineer_id: str, category: str, solved: bool) -> None:
        ab = self._ab(engineer_id, category)
        ab[0 if solved else 1] += 1

    def success(self, engineer_id: str, category: str) -> float:
        a, b = self._ab(engineer_id, category)
        return a / (a + b)

    def observations(self, engineer_id: str, category: str) -> int:
        a, b = self._ab(engineer_id, category)
        return int(round(a + b - self.n0))


@dataclass
class WorkItem:
    ticket_id: str
    category: Optional[str]
    severity: str
    customer_id: str
    expected_minutes: float
    assigned_at: float
    started_at: Optional[float] = None


@dataclass
class EngineerRuntime:
    engineer: Engineer
    in_progress: dict[str, WorkItem] = field(default_factory=dict)
    queued: dict[str, WorkItem] = field(default_factory=dict)  # assigned but not started yet
    assignment_log: list[tuple[float, float]] = field(default_factory=list)  # (time, expected minutes)
    customers: dict[str, float] = field(default_factory=dict)  # customer_id -> last time served
    sev_a_starts: list[float] = field(default_factory=list)  # when they started Sev A tickets (fatigue)
    worked: list[tuple[float, float]] = field(default_factory=list)  # (finish time, minutes worked)


class TeamState:
    def __init__(
        self,
        engineers: Iterable[Engineer],
        oof_days: Optional[dict[str, set[int]]] = None,
        stats: Optional[HandlingTimeStats] = None,
        fairness_window: float = 2 * MINUTES_PER_DAY,
        continuity_window: float = 5 * MINUTES_PER_DAY,
    ) -> None:
        self.engineers: dict[str, Engineer] = {e.id: e for e in engineers}
        self.runtime: dict[str, EngineerRuntime] = {e.id: EngineerRuntime(e) for e in self.engineers.values()}
        self.oof_days: dict[str, set[int]] = {e_id: set() for e_id in self.engineers}
        for e_id, days in (oof_days or {}).items():
            self.oof_days[e_id] = set(days)
        self.stats = stats or HandlingTimeStats()
        self.beliefs = SkillBeliefs(self.engineers.values())
        self.meeting_until: dict[str, float] = {}  # v4: from the Outlook calendar (getSchedule)
        self.fairness_window = fairness_window
        self.continuity_window = continuity_window

    # ------------------------------------------------------------------ reads
    def is_available(self, engineer_id: str, now: float) -> bool:
        """False if the engineer is out of office (OOF) on the current working day."""
        return day_of(now) not in self.oof_days[engineer_id]

    def next_available_time(self, engineer_id: str, now: float) -> float:
        d = day_of(now)
        if d not in self.oof_days[engineer_id]:
            return now
        while d in self.oof_days[engineer_id]:
            d += 1
        return d * MINUTES_PER_DAY

    def expected_minutes(self, engineer_id: str, ticket: Ticket) -> float:
        return self.stats.estimate(engineer_id, ticket.category, ticket.severity)

    def projected_wait(self, engineer_id: str, severity: str, now: float) -> float:
        """Roughly how many minutes until this engineer could START a new ticket.

        We replay their workload on paper: each of their parallel slots finishes its
        current ticket, then picks up queued tickets that would be served before the
        new one (same or higher priority). The earliest free slot is the answer.
        """
        rt = self.runtime[engineer_id]
        cap = rt.engineer.max_concurrent
        slots = []
        for w in rt.in_progress.values():
            elapsed = now - (w.started_at if w.started_at is not None else now)
            slots.append(max(w.expected_minutes - elapsed, 0.1 * w.expected_minutes))
        slots.extend([0.0] * max(cap - len(slots), 0))
        heapq.heapify(slots)
        ahead = sorted(
            (w for w in rt.queued.values() if SEVERITY_PRIORITY[w.severity] <= SEVERITY_PRIORITY[severity]),
            key=lambda w: (SEVERITY_PRIORITY[w.severity], w.assigned_at),
        )
        for w in ahead:
            s = heapq.heappop(slots)
            heapq.heappush(slots, s + w.expected_minutes)
        wait = slots[0]
        # An engineer who is OOF today cannot start before they are back,
        # and someone in a meeting cannot start before it ends.
        back = self.next_available_time(engineer_id, now) - now
        meeting = self.meeting_until.get(engineer_id, now) - now
        return max(wait, back, meeting)

    def load_ratio(self, engineer_id: str) -> float:
        """Severity-weighted number of open tickets divided by parallel capacity."""
        rt = self.runtime[engineer_id]
        load = sum(SEVERITY_LOAD_WEIGHT[w.severity] for w in [*rt.in_progress.values(), *rt.queued.values()])
        return load / rt.engineer.max_concurrent

    def open_count(self, engineer_id: str) -> int:
        rt = self.runtime[engineer_id]
        return len(rt.in_progress) + len(rt.queued)

    def recent_workload(self, engineer_id: str, now: float) -> float:
        """Expected minutes of work assigned to this engineer within the fairness window."""
        since = now - self.fairness_window
        return sum(m for t, m in self.runtime[engineer_id].assignment_log if t >= since)

    def team_average_recent_workload(self, now: float) -> float:
        ids = [e for e in self.engineers if self.is_available(e, now)] or list(self.engineers)
        return sum(self.recent_workload(e, now) for e in ids) / len(ids)

    def served_customer_recently(self, engineer_id: str, customer_id: str, now: float) -> bool:
        last = self.runtime[engineer_id].customers.get(customer_id)
        return last is not None and now - last <= self.continuity_window

    # v3 reads ---------------------------------------------------------------
    @staticmethod
    def remaining_shift(now: float) -> float:
        """Working minutes left until this engineer's day ends."""
        return MINUTES_PER_DAY - (now % MINUTES_PER_DAY)

    def open_categories(self, engineer_id: str) -> set[str]:
        rt = self.runtime[engineer_id]
        return {w.category for w in [*rt.in_progress.values(), *rt.queued.values()] if w.category}

    def free_slots(self, engineer_id: str) -> int:
        rt = self.runtime[engineer_id]
        return max(rt.engineer.max_concurrent - len(rt.in_progress) - len(rt.queued), 0)

    def sev_a_recent(self, engineer_id: str, now: float, window: float = MINUTES_PER_DAY) -> int:
        return sum(1 for t in self.runtime[engineer_id].sev_a_starts if now - t <= window)

    def worked_recent(self, engineer_id: str, now: float, window: float = MINUTES_PER_DAY) -> float:
        return sum(m for t, m in self.runtime[engineer_id].worked if now - t <= window)

    # -------------------------------------------------------------- mutations
    def on_assigned(self, engineer_id: str, ticket: Ticket, now: float) -> WorkItem:
        expected = self.expected_minutes(engineer_id, ticket)
        item = WorkItem(ticket.id, ticket.category, ticket.severity, ticket.customer_id, expected, now)
        rt = self.runtime[engineer_id]
        rt.queued[ticket.id] = item
        rt.assignment_log.append((now, expected))
        # keep the log small: drop entries far outside the fairness window
        if len(rt.assignment_log) > 500:
            rt.assignment_log = [(t, m) for t, m in rt.assignment_log if t >= now - self.fairness_window]
        return item

    def on_started(self, engineer_id: str, ticket_id: str, now: float) -> None:
        rt = self.runtime[engineer_id]
        item = rt.queued.pop(ticket_id)
        item.started_at = now
        rt.in_progress[ticket_id] = item
        if item.severity == "A":
            rt.sev_a_starts.append(now)

    def on_released(
        self, engineer_id: str, ticket_id: str, now: Optional[float] = None,
        worked_minutes: float = 0.0, true_category: Optional[str] = None,
    ) -> None:
        """Engineer gives the ticket back (escalation / reassignment)."""
        rt = self.runtime[engineer_id]
        rt.in_progress.pop(ticket_id, None)
        rt.queued.pop(ticket_id, None)
        if now is not None and worked_minutes:
            rt.worked.append((now, worked_minutes))
        if true_category is not None:
            self.beliefs.record(engineer_id, true_category, solved=False)

    def on_finished(
        self, engineer_id: str, ticket_id: str, now: float, actual_minutes: float, final_category: str, severity: str, customer_id: str
    ) -> None:
        rt = self.runtime[engineer_id]
        rt.in_progress.pop(ticket_id, None)
        rt.customers[customer_id] = now
        rt.worked.append((now, actual_minutes))
        # History is recorded under the FINAL (corrected) category: after solving it,
        # the engineer knows what the ticket really was.
        self.stats.record(engineer_id, final_category, severity, actual_minutes)
        self.beliefs.record(engineer_id, final_category, solved=True)
