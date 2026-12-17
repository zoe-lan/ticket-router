"""v3 expected-cost engine, learned skills and batch matching."""

from dataclasses import replace

import pytest

from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.cost_model import CostParams, ExpectedCostEngine
from ticket_router.models import Engineer, Ticket, load_team
from ticket_router.simulation import compute_metrics, run_simulation
from ticket_router.state import SkillBeliefs, TeamState
from ticket_router.strategies import make_strategy
from ticket_router.taxonomy import CATEGORY_CODES


def eng(id_, skill=0.8, goals=(), langs=("en", "zh"), cap=3):
    return Engineer(id_, id_.upper(), f"{id_}@example.com", langs, {c: (skill if c == "identity_access" else 0.1) for c in CATEGORY_CODES},
                    cap, learning_goals=goals)


def ticket(**kw):
    base = dict(id="T1", created_at=0.0, title="t", body="b", language="en", severity="B", customer_id="C1",
                category="identity_access", true_category="identity_access")
    base.update(kw)
    return Ticket(**base)


def test_costs_are_in_minutes_and_the_cheapest_wins():
    team = TeamState([eng("a", 0.9), eng("b", 0.4)])
    d = ExpectedCostEngine().decide(ticket(), team, now=10)
    assert d.engineer_id == "a"
    assert d.candidates[0].total < d.candidates[1].total
    comp = d.candidates[0].components
    assert {"handling", "wait", "breach", "rework", "overnight", "fairness", "context", "growth"} <= set(comp)


def test_strategic_customer_makes_waiting_more_expensive():
    team = TeamState([eng("a", 0.9)])
    e = ExpectedCostEngine()
    for i in range(3):  # make a wait
        t = Ticket(f"X{i}", 0, "t", "b", "en", "B", "C9", category="identity_access")
        team.on_assigned("a", t, 0)
    std = e.score(team.engineers["a"], ticket(customer_tier="standard"), team, 5).components["wait"]
    vip = e.score(team.engineers["a"], ticket(customer_tier="strategic"), team, 5).components["wait"]
    assert vip == pytest.approx(2.5 * std)


def test_work_spilling_past_the_shift_end_costs_more():
    team = TeamState([eng("a", 0.9)])
    e = ExpectedCostEngine()
    early = e.score(team.engineers["a"], ticket(), team, 10).components["overnight"]
    late = e.score(team.engineers["a"], ticket(), team, 470).components["overnight"]
    assert early == 0 and late > 0


def test_growth_bonus_only_for_low_risk_practice_tickets():
    team = TeamState([eng("a", 0.5, goals=("identity_access",))])
    e = ExpectedCostEngine()
    assert e.score(team.engineers["a"], ticket(severity="C"), team, 10).components["growth"] < 0
    assert e.score(team.engineers["a"], ticket(severity="B"), team, 10).components["growth"] == 0
    assert e.score(team.engineers["a"], ticket(severity="C", customer_tier="strategic"), team, 10).components["growth"] == 0


def test_disabled_components_are_zero():
    team = TeamState([eng("a", 0.9)])
    c = ExpectedCostEngine(CostParams(disabled=("wait", "handling"))).score(team.engineers["a"], ticket(), team, 10).components
    assert c["wait"] == 0 and c["handling"] == 0


def test_unsure_classifier_flags_the_ticket():
    team = TeamState([eng("a", 0.9)])
    assert ExpectedCostEngine().decide(ticket(category_confidence=0.3), team, 10).needs_review


def test_skill_beliefs_learn_from_outcomes():
    b = SkillBeliefs([eng("a", 0.5)], prior_strength=6)
    prior = b.success("a", "identity_access")
    for _ in range(30):
        b.record("a", "identity_access", solved=True)
    assert b.success("a", "identity_access") > prior and b.observations("a", "identity_access") == 30
    for _ in range(30):
        b.record("a", "identity_access", solved=False)
    assert 0.4 < b.success("a", "identity_access") < 0.7


@pytest.fixture(scope="module")
def world():
    cfg = load_config()
    return cfg, load_team(DEFAULT_TEAM), replace(cfg.realistic_sim(), days=4)


def test_expected_cost_and_batch_run_in_the_realistic_world(world):
    cfg, team, sim = world
    for name in ("expected_cost", "batch_pull"):
        m = compute_metrics(run_simulation(team, make_strategy(name, engine=cfg.cost_engine()), sim, 1))
        assert m["unresolved"] == 0 and m["tickets"] > 300


def test_learning_reduces_the_error_in_hand_off_risk(world):
    cfg, team, sim = world
    m = compute_metrics(run_simulation(team, make_strategy("expected_cost", engine=cfg.cost_engine()), sim, 1))
    assert m["skill_error_learned"] < m["skill_error_declared"]
