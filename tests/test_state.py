"""Tests for workload projection and the learned handling-time estimates."""

import pytest

from ticket_router.models import Engineer, Ticket
from ticket_router.state import HandlingTimeStats, TeamState
from ticket_router.taxonomy import CATEGORIES, CATEGORY_CODES, MINUTES_PER_DAY


def one_engineer(cap=2):
    return Engineer("a", "A", "a@example.com", ("en",), {c: 0.5 for c in CATEGORY_CODES}, cap)


def add_work(team, tid, sev="B", minutes=100.0, start_at=None):
    t = Ticket(tid, 0, "t", "b", "en", sev, "C1", category="identity_access")
    team.on_assigned("a", t, 0)
    team.runtime["a"].queued[tid].expected_minutes = minutes
    if start_at is not None:
        team.on_started("a", tid, start_at)


def test_free_slot_means_no_wait():
    team = TeamState([one_engineer(cap=2)])
    add_work(team, "X1", start_at=0)
    assert team.projected_wait("a", "B", now=10) == 0.0


def test_full_slots_wait_for_the_earliest_finish():
    team = TeamState([one_engineer(cap=2)])
    add_work(team, "X1", minutes=100, start_at=0)
    add_work(team, "X2", minutes=50, start_at=0)
    assert team.projected_wait("a", "B", now=10) == pytest.approx(40)  # X2 has 40 minutes left


def test_queued_higher_priority_work_goes_first_but_lower_priority_does_not():
    team = TeamState([one_engineer(cap=1)])
    add_work(team, "X1", minutes=60, start_at=0)
    add_work(team, "X2", sev="A", minutes=30)  # queued, more urgent than a new B ticket
    add_work(team, "X3", sev="C", minutes=500)  # queued, less urgent
    assert team.projected_wait("a", "B", now=0) == pytest.approx(90)


def test_out_of_office_pushes_the_start_to_the_next_working_day():
    team = TeamState([one_engineer()], oof_days={"a": {0}})
    assert team.projected_wait("a", "B", now=100) == pytest.approx(MINUTES_PER_DAY - 100)


def test_shrinkage_moves_from_team_prior_to_own_median():
    stats = HandlingTimeStats(shrink_k=5)
    prior = CATEGORIES["billing_license"].base_minutes
    assert stats.estimate("a", "billing_license", "B") == pytest.approx(prior)
    for _ in range(50):
        stats.record("a", "billing_license", "B", 20.0)
    est = stats.estimate("a", "billing_license", "B")
    assert 20.0 < est < 30.0  # close to own median, a bit pulled toward the team
