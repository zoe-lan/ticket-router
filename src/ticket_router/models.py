"""Core data model: what a ticket is, what an engineer is.

Design rule worth remembering for interviews:
    The ROUTER may only read "router-visible" fields. Fields marked HIDDEN exist
    only so the simulator can play out what really happens (true category, true
    complexity, an engineer's real speed). A real system would never know them in
    advance, so the router code never reads them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml

from .taxonomy import CATEGORY_CODES, LANGUAGES, SEVERITIES

DEFAULT_SKILL = 0.1  # skill level for any category not listed in team.yaml
CUSTOMER_TIERS = ("standard", "premium", "strategic")


@dataclass
class Ticket:
    id: str
    created_at: float  # working minutes since the start of the simulation
    title: str
    body: str
    language: str  # "zh" | "en"
    severity: str  # "A" | "B" | "C"
    customer_id: str

    # Router-visible: filled in by the ticket-understanding step (v1: oracle/TA, v2: classifier).
    # None means "we don't know yet" -> a TA has to triage it.
    category: Optional[str] = None
    # v3 router-visible extras (from the classifier, the CRM or the ticket history)
    secondary_category: Optional[str] = None  # a second, smaller issue in the same ticket
    complexity_level: Optional[str] = None  # "low" | "medium" | "high" (None = unknown)
    customer_tier: str = "standard"  # "standard" | "premium" | "strategic"
    escalation_risk: bool = False  # angry customer or repeat contact about the same problem
    category_confidence: float = 1.0  # how sure the classifier was

    # HIDDEN (simulation / evaluation only)
    true_category: Optional[str] = None
    complexity: float = 1.0
    true_secondary: Optional[str] = None

    def __post_init__(self) -> None:
        if self.language not in LANGUAGES:
            raise ValueError(f"unknown language {self.language!r}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"unknown severity {self.severity!r}")
        for c in (self.category, self.true_category, self.secondary_category, self.true_secondary):
            if c is not None and c not in CATEGORY_CODES:
                raise ValueError(f"unknown category {c!r}")
        if self.customer_tier not in CUSTOMER_TIERS:
            raise ValueError(f"unknown customer tier {self.customer_tier!r}")
        if self.complexity_level not in (None, "low", "medium", "high"):
            raise ValueError(f"unknown complexity level {self.complexity_level!r}")


@dataclass(frozen=True)
class Engineer:
    id: str
    name: str
    email: str
    languages: tuple[str, ...]
    skills: dict[str, float]  # category code -> 0..1, from the team's skill matrix
    max_concurrent: int = 3  # how many tickets they actively work on in parallel

    # HIDDEN: real working speed (1.0 = average, 0.85 = 15% faster). The router
    # never reads this; it has to learn speed from observed handling times.
    speed: float = 1.0
    # v3: categories this person wants to grow in (they get low-risk practice tickets)
    learning_goals: tuple[str, ...] = ()

    def skill(self, category: Optional[str]) -> float:
        if category is None:
            return 0.0
        return self.skills.get(category, DEFAULT_SKILL)

    def speaks(self, language: str) -> bool:
        return language in self.languages


def load_team(path: str | Path) -> list[Engineer]:
    """Load the team (skill matrix) from a YAML file such as data/team.yaml."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    team: list[Engineer] = []
    for item in raw["engineers"]:
        skills = {c: DEFAULT_SKILL for c in CATEGORY_CODES}
        for code, level in (item.get("skills") or {}).items():
            if code not in CATEGORY_CODES:
                raise ValueError(f"{item['id']}: unknown skill category {code!r}")
            if not 0.0 <= float(level) <= 1.0:
                raise ValueError(f"{item['id']}: skill {code} must be between 0 and 1")
            skills[code] = float(level)
        langs = tuple(item["languages"])
        for lang in langs:
            if lang not in LANGUAGES:
                raise ValueError(f"{item['id']}: unknown language {lang!r}")
        team.append(
            Engineer(
                id=item["id"],
                name=item["name"],
                email=item["email"],
                languages=langs,
                skills=skills,
                max_concurrent=int(item.get("max_concurrent", 3)),
                speed=float(item.get("speed", 1.0)),
                learning_goals=tuple(item.get("learning_goals") or ()),
            )
        )
    ids = [e.id for e in team]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate engineer ids in team file")
    return team


@dataclass
class TicketRecord:
    """What happened to one ticket in a simulation run (used for metrics)."""

    ticket_id: str
    severity: str
    true_category: str
    created_at: float
    first_start_at: Optional[float] = None
    resolved_at: Optional[float] = None
    assignees: list[str] = field(default_factory=list)
    escalations: int = 0
    needs_review: bool = False
    ta_triaged: bool = False
    final_skill: Optional[float] = None
    customer_tier: str = "standard"
    overnight: bool = False  # work was interrupted by the end of the working day
    growth: bool = False  # given to someone as a learning opportunity
