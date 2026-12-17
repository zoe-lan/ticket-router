"""Run the v1 experiments: same tickets, different strategies, many random seeds."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Callable, Optional

import numpy as np

from .config import AppConfig
from .models import Engineer
from .scoring import Weights
from .simulation import CategoryNoise, compute_metrics, run_simulation
from .strategies import make_strategy

STRATEGY_ORDER = ["weighted", "skill_only", "least_loaded", "round_robin", "random"]


def aggregate(runs: list[dict[str, float]]) -> dict[str, dict[str, float]]:
    """mean and standard deviation of every metric across seeds."""
    keys = runs[0].keys()
    return {
        k: {"mean": float(np.mean([r[k] for r in runs])), "std": float(np.std([r[k] for r in runs], ddof=1)) if len(runs) > 1 else 0.0}
        for k in keys
    }


def run_many(
    team: list[Engineer],
    cfg: AppConfig,
    strategy_name: str,
    seeds: list[int],
    weights: Optional[Weights] = None,
    tickets_per_day: Optional[float] = None,
    category_noise_factory: Optional[Callable[[], CategoryNoise]] = None,
) -> tuple[list[dict[str, float]], dict[str, list[float]]]:
    sim_cfg = replace(cfg.sim) if tickets_per_day is None else replace(cfg.sim, tickets_per_day=tickets_per_day)
    metrics, busy = [], {e.id: [] for e in team}
    for seed in seeds:
        strategy = make_strategy(strategy_name, seed=seed, engine=cfg.engine(weights))
        noise = category_noise_factory() if category_noise_factory else None
        result = run_simulation(team, strategy, sim_cfg, seed, category_noise=noise)
        metrics.append(compute_metrics(result))
        for e_id, minutes in result.busy_minutes.items():
            busy[e_id].append(minutes)
    return metrics, busy


def run_v1_experiments(team: list[Engineer], cfg: AppConfig, seeds: Optional[list[int]] = None, verbose: bool = True) -> dict:
    seeds = seeds or list(range(1, cfg.sim.seeds + 1))
    log = print if verbose else (lambda *a, **k: None)
    t0 = time.time()
    out: dict = {"config": {"tickets_per_day": cfg.sim.tickets_per_day, "days": cfg.sim.days, "seeds": seeds}}

    # E1: strategy comparison at the default load
    log(f"[E1] comparing {len(STRATEGY_ORDER)} strategies x {len(seeds)} seeds ...")
    e1, workload = {}, {}
    for name in STRATEGY_ORDER:
        runs, busy = run_many(team, cfg, name, seeds)
        e1[name] = aggregate(runs)
        workload[name] = {e_id: float(np.mean(v)) for e_id, v in busy.items()}
    out["strategy_comparison"] = e1
    out["workload_by_engineer"] = workload

    # E2: load sweep
    levels = cfg.experiments.get("load_levels", [70, 90, 110])
    log(f"[E2] load sweep {levels} ...")
    e2: dict = {}
    for name in STRATEGY_ORDER:
        e2[name] = {}
        for tpd in levels:
            runs, _ = run_many(team, cfg, name, seeds, tickets_per_day=tpd)
            e2[name][str(tpd)] = aggregate(runs)
    out["load_sweep"] = {"levels": levels, "results": e2}

    # E3: weight sensitivity (weighted strategy only)
    variants = cfg.experiments.get("weight_variants", {})
    log(f"[E3] weight sensitivity: {list(variants)} ...")
    e3: dict = {}
    for vname, w in variants.items():
        runs, busy = run_many(team, cfg, "weighted", seeds, weights=Weights(**w))
        e3[vname] = {"weights": w, "metrics": aggregate(runs)}
    out["weight_sensitivity"] = e3

    out["runtime_seconds"] = round(time.time() - t0, 1)
    log(f"done in {out['runtime_seconds']}s")
    return out


# ============================================================================ v3
V3_STRATEGIES = [
    # (label, strategy name, cost-engine overrides or None for the v1 weighted engine)
    ("weighted (v1)", "weighted", None),
    ("expected_cost", "expected_cost", {"learning": False}),
    ("expected_cost + learning", "expected_cost", {"learning": True}),
    ("batch_pull + learning", "batch_pull", {"learning": True}),
]
ABLATE = ["wait", "breach", "rework", "overnight", "reserve", "fairness", "context", "fatigue",
          "escalation_risk", "growth", "tier", "complexity"]


def _run_v3(team, cfg, sim_cfg, strategy_name, overrides, seeds):
    metrics = []
    for seed in seeds:
        engine = cfg.engine() if overrides is None else cfg.cost_engine(**overrides)
        strategy = make_strategy(strategy_name, seed=seed, engine=engine)
        if hasattr(strategy, "interval"):
            strategy.interval = cfg.batch.get("interval_minutes", 15)
            strategy.max_wait_fraction = cfg.batch.get("max_wait_fraction", 0.5)
        metrics.append(compute_metrics(run_simulation(team, strategy, sim_cfg, seed)))
    agg = aggregate(metrics)
    agg["per_seed_outcome_cost"] = [m["outcome_cost_per_ticket"] for m in metrics]  # for paired comparisons
    return agg


def run_v3_experiments(team: list[Engineer], cfg: AppConfig, seeds: Optional[list[int]] = None, verbose: bool = True) -> dict:
    seeds = seeds or list(range(1, cfg.sim.seeds + 1))
    log = print if verbose else (lambda *a, **k: None)
    t0 = time.time()
    real = cfg.realistic_sim()
    out: dict = {"config": {"tickets_per_day": real.tickets_per_day, "days": real.days, "seeds": seeds, "realism": cfg.realism}}

    log("[v3 E1] strategies in the realistic world ...")
    out["realistic"] = {label: _run_v3(team, cfg, real, name, ov, seeds) for label, name, ov in V3_STRATEGIES}

    log("[v3 E1b] same strategies in the simple v1 world (no regression?) ...")
    out["simple_world"] = {label: _run_v3(team, cfg, cfg.sim, name, ov, seeds) for label, name, ov in V3_STRATEGIES[:3]}

    log(f"[v3 E2] ablation: remove one dimension at a time ({len(ABLATE)} runs) ...")
    out["ablation"] = {"full": out["realistic"]["expected_cost + learning"]}
    for comp in ABLATE:
        out["ablation"][comp] = _run_v3(team, cfg, real, "expected_cost", {"learning": True, "disabled": (comp,)}, seeds)

    log("[v3 E3] when does learning pay off? (skill-matrix error 0 / 0.2 / 0.35) ...")
    from dataclasses import replace as _replace

    out["learning"] = {}
    for sd in (0.0, 0.2, 0.35):
        world = _replace(real, skill_noise_sd=sd)
        out["learning"][str(sd)] = {
            "no learning": _run_v3(team, cfg, world, "expected_cost", {"learning": False}, seeds),
            "learning": _run_v3(team, cfg, world, "expected_cost", {"learning": True}, seeds),
        }
    log("[v3 E4] price of reserving a Sev A slot (0 / 150 / 300 / 600) ...")
    out["reserve_price"] = {
        str(price): _run_v3(team, cfg, real, "expected_cost", {"learning": True, "reserve_cost": price}, seeds)
        for price in (0, 150, 300, 600)
    }
    out["runtime_seconds"] = round(time.time() - t0, 1)
    log(f"done in {out['runtime_seconds']}s")
    return out
