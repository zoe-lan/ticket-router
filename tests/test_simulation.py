"""Tests for the simulator: reproducible, complete, and sane."""

from dataclasses import replace

import pytest

from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.models import load_team
from ticket_router.simulation import compute_metrics, gini, run_simulation
from ticket_router.strategies import make_strategy
from ticket_router.understanding.confusion import perfect_noise


@pytest.fixture(scope="module")
def setup():
    cfg = load_config()
    cfg.sim = replace(cfg.sim, days=4)
    return cfg, load_team(DEFAULT_TEAM)


def run(setup, name, seed=1, noise=None):
    cfg, team = setup
    return run_simulation(team, make_strategy(name, seed=seed, engine=cfg.engine()), cfg.sim, seed, category_noise=noise)


def test_same_seed_same_result(setup):
    assert compute_metrics(run(setup, "weighted")) == compute_metrics(run(setup, "weighted"))


def test_every_ticket_gets_resolved(setup):
    r = run(setup, "round_robin")
    assert r.records and all(rec.resolved_at is not None for rec in r.records)
    assert all(rec.first_start_at >= rec.created_at for rec in r.records)


def test_weighted_beats_round_robin(setup):
    w = compute_metrics(run(setup, "weighted"))
    rr = compute_metrics(run(setup, "round_robin"))
    assert w["reassign_rate"] < rr["reassign_rate"]
    assert w["wait_p90"] < rr["wait_p90"]


def test_perfect_classifier_changes_nothing(setup):
    assert compute_metrics(run(setup, "weighted")) == compute_metrics(run(setup, "weighted", noise=perfect_noise()))


def test_gini():
    assert gini([1, 1, 1, 1]) == pytest.approx(0.0)
    assert gini([0, 0, 0, 10]) == pytest.approx(0.75)


def test_v1_and_v3_experiment_runners_work_end_to_end():
    from ticket_router.experiments import run_v1_experiments, run_v3_experiments

    cfg = load_config()
    cfg.sim = replace(cfg.sim, days=2)
    cfg.experiments["load_levels"] = [90]
    cfg.experiments["weight_variants"] = {"default": cfg.experiments["weight_variants"]["default"]}
    team = load_team(DEFAULT_TEAM)
    v1 = run_v1_experiments(team, cfg, seeds=[1], verbose=False)
    assert set(v1) >= {"strategy_comparison", "load_sweep", "weight_sensitivity"}
    v3 = run_v3_experiments(team, cfg, seeds=[1, 2], verbose=False)
    assert set(v3) >= {"realistic", "simple_world", "ablation", "learning", "reserve_price"}
