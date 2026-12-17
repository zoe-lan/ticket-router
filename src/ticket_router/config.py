"""Load config/default.yaml into typed objects."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import yaml

from .scoring import ConfidencePolicy, Constraints, ScoringEngine, Weights

import os

# The folder that holds config/, data/ and reports/. In Docker it is set with TICKET_ROUTER_HOME.
PROJECT_ROOT = Path(os.getenv("TICKET_ROUTER_HOME") or Path(__file__).resolve().parents[2])
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "default.yaml"
DEFAULT_TEAM = PROJECT_ROOT / "data" / "team.yaml"


@dataclass
class SimConfig:
    days: int = 10
    tickets_per_day: float = 90
    seeds: int = 10
    oof_probability: float = 0.08
    n_customers: int = 150
    customer_zipf: float = 1.1
    complexity_sigma: float = 0.35
    noise_sigma: float = 0.25
    escalation_base_probability: float = 0.03
    escalation_skill_threshold: float = 0.40
    escalation_max_probability: float = 0.80
    ta_triage_minutes: float = 30
    # v3 "realistic world" switches (all off by default, so v1/v2 numbers never change)
    skill_noise_sd: float = 0.0
    multi_issue_rate: float = 0.0
    context_switch_penalty: float = 0.0
    observe_complexity: bool = False
    escalation_risk_rate: float = 0.0
    overnight_resume_penalty: float = 0.0
    tier_mix: dict[str, float] = field(default_factory=lambda: {"standard": 0.70, "premium": 0.25, "strategic": 0.05})
    category_mix: dict[str, float] = field(default_factory=dict)
    severity_mix: dict[str, float] = field(default_factory=dict)
    language_mix: dict[str, float] = field(default_factory=dict)


@dataclass
class AppConfig:
    weights: Weights
    constraints: Constraints
    confidence: ConfidencePolicy
    sim: SimConfig
    experiments: dict[str, Any]
    llm: dict[str, Any] = field(default_factory=dict)
    cost: dict[str, Any] = field(default_factory=dict)
    batch: dict[str, Any] = field(default_factory=dict)
    realism: dict[str, Any] = field(default_factory=dict)

    def engine(self, weights: Optional[Weights] = None) -> ScoringEngine:
        return ScoringEngine(weights or self.weights, self.constraints, self.confidence)

    def cost_engine(self, **overrides):
        from .cost_model import CostParams, ExpectedCostEngine

        return ExpectedCostEngine(CostParams.from_config(self.cost, **overrides), self.constraints, self.confidence)

    def realistic_sim(self) -> "SimConfig":
        """The v3 'realistic world': v1 settings plus every realism switch from config."""
        from dataclasses import replace

        return replace(self.sim, **{k: v for k, v in self.realism.items() if k in SimConfig.__dataclass_fields__})


def load_config(path: str | Path = DEFAULT_CONFIG) -> AppConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    s = raw["scoring"]
    return AppConfig(
        weights=Weights(**s["weights"]),
        constraints=Constraints(**s["constraints"]),
        confidence=ConfidencePolicy(**s["confidence"]),
        sim=SimConfig(**raw["simulation"]),
        experiments=raw.get("experiments", {}),
        llm=raw.get("llm", {}),
        cost=raw.get("cost", {}),
        batch=raw.get("batch", {}),
        realism=raw.get("realism", {}),
    )
