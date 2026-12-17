"""Tests for the scoring engine: every hard rule, the relaxation path, explanations."""

import pytest

from ticket_router.models import Engineer, Ticket
from ticket_router.scoring import ScoringEngine, explain
from ticket_router.state import TeamState
from ticket_router.taxonomy import CATEGORY_CODES


def eng(id_, langs=("zh", "en"), skills=None, cap=3):
    s = {c: 0.1 for c in CATEGORY_CODES}
    s.update(skills or {})
    return Engineer(id_, f"Name {id_}", f"{id_}@example.com", tuple(langs), s, cap)


def ticket(cat="identity_access", sev="B", lang="en", cust="C1", tid="T1"):
    return Ticket(tid, 0.0, "title", "body", lang, sev, cust, category=cat, true_category=cat)


@pytest.fixture
def engine():
    return ScoringEngine()


def test_picks_the_expert_when_everyone_is_free(engine):
    team = TeamState([eng("a", skills={"identity_access": 0.9}), eng("b", skills={"identity_access": 0.4})])
    d = engine.decide(ticket(), team, now=10)
    assert d.engineer_id == "a"
    assert d.confidence == "high" and not d.needs_review


def test_out_of_office_is_never_chosen(engine):
    team = TeamState(
        [eng("a", skills={"identity_access": 0.9}), eng("b", skills={"identity_access": 0.5})],
        oof_days={"a": {0}},
    )
    d = engine.decide(ticket(), team, now=10)
    assert d.engineer_id == "b"
    assert "out of office" in d.excluded["a"]


def test_language_is_a_hard_rule(engine):
    team = TeamState([eng("a", langs=("en",), skills={"identity_access": 0.9}), eng("b", skills={"identity_access": 0.5})])
    d = engine.decide(ticket(lang="zh"), team, now=10)
    assert d.engineer_id == "b"
    assert "language" in d.excluded["a"]


def test_sev_a_needs_a_real_expert(engine):
    team = TeamState([eng("a", skills={"identity_access": 0.5}), eng("b", skills={"identity_access": 0.7})])
    d = engine.decide(ticket(sev="A"), team, now=10)
    assert d.engineer_id == "b"
    assert "skill" in d.excluded["a"]


def test_busy_expert_is_skipped_when_they_cannot_start_within_sla(engine):
    expert, backup = eng("a", skills={"identity_access": 0.95}, cap=1), eng("b", skills={"identity_access": 0.6})
    team = TeamState([expert, backup])
    # fill the expert's only slot with a long ticket and queue two more behind it
    for i in range(3):
        t = Ticket(f"X{i}", 0, "t", "b", "en", "B", "C9", category="data_database")
        team.on_assigned("a", t, 0)
        team.runtime["a"].queued[t.id].expected_minutes = 300
    team.on_started("a", "X0", 0)
    d = engine.decide(ticket(sev="A"), team, now=1)  # Sev A SLA = 60 minutes
    assert d.engineer_id == "b"
    assert "SLA" in d.excluded["a"]


def test_relaxes_rules_and_flags_review_when_nobody_qualifies(engine):
    team = TeamState([eng("a", langs=("en",), skills={"billing_license": 0.1})])
    d = engine.decide(ticket(cat="billing_license", lang="zh"), team, now=10)
    assert d.engineer_id == "a"
    assert d.needs_review and d.confidence == "low"
    assert d.relaxed  # at least one rule had to be relaxed


def test_unknown_category_goes_to_the_ta(engine):
    team = TeamState([eng("a")])
    t = ticket()
    t.category = None
    d = engine.decide(t, team, now=10)
    assert d.engineer_id is None and d.needs_review


def test_scores_are_between_0_and_1_and_explained(engine):
    team = TeamState([eng("a", skills={"identity_access": 0.9}), eng("b", skills={"identity_access": 0.7})])
    t = ticket()
    d = engine.decide(t, team, now=10)
    for c in d.candidates:
        assert 0.0 <= c.total <= 1.0
        assert set(c.components) == {"skill", "wait", "fairness", "continuity", "speed"}
    lines = explain(d, t, team)
    assert any("Skill match" in line for line in lines)
    assert any("Runner-up" in line for line in lines)


def test_continuity_bonus_prefers_previous_owner(engine):
    a, b = eng("a", skills={"identity_access": 0.8}), eng("b", skills={"identity_access": 0.8})
    team = TeamState([a, b])
    team.runtime["b"].customers["C1"] = 5.0
    d = engine.decide(ticket(cust="C1"), team, now=10)
    assert d.engineer_id == "b"
    assert d.candidates[0].components["continuity"] == 1.0
