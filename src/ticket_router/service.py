"""One service object that the web console, the MCP server, the exception agent and
the Microsoft Graph webhook all share. It owns the team state, the classifier, the
expected-cost engine, the notifier and the database, so every entry point behaves
the same way and leaves the same audit trail.
"""

from __future__ import annotations

import re
from dataclasses import asdict
from typing import Any, Optional

from .config import PROJECT_ROOT, AppConfig
from .cost_model import explain_cost
from .data_gen import generate_training_set
from .demo import build_demo_state
from .models import Engineer, Ticket
from .notify import Notifier, OutboxNotifier, compose_assignment_email
from .scoring import AssignmentDecision
from .store import Store
from .taxonomy import CATEGORIES, CATEGORY_CODES, SEVERITY_SLA_MINUTES

CJK = re.compile(r"[\u4e00-\u9fff]")


def detect_language(text: str) -> str:
    return "zh" if len(CJK.findall(text)) >= 2 else "en"


def tier_for(customer_id: str) -> str:
    """A stand-in for the CRM: C001-C005 strategic, C006-C030 premium, the rest standard."""
    digits = "".join(ch for ch in customer_id if ch.isdigit())
    n = int(digits) if digits else 999
    return "strategic" if n <= 5 else ("premium" if n <= 30 else "standard")


class RouterService:
    def __init__(
        self,
        cfg: AppConfig,
        team: list[Engineer],
        store: Optional[Store] = None,
        classifier: Any = None,
        notifier: Optional[Notifier] = None,
        notifier_mode: str = "outbox",
    ) -> None:
        self.cfg = cfg
        self.team = team
        self.store = store or Store()
        self.state, self.now = build_demo_state(team)
        self.engine = cfg.cost_engine()
        self.classifier = classifier or self._default_classifier()
        self.notifier = notifier or OutboxNotifier(PROJECT_ROOT / "outbox")
        self.notifier_mode = notifier_mode
        self._history = None
        self.agent = None  # set by agent.ExceptionAgent when it is created

    # ---------------------------------------------------------------- setup
    def _default_classifier(self):
        from .understanding.llm import LLMClassifier, llm_configured

        ok, _ = llm_configured()
        if ok:
            return LLMClassifier()
        from .understanding.ml import TfidfClassifier

        return TfidfClassifier().fit(generate_training_set(1600, seed=123))

    @property
    def history(self):
        if self._history is None:
            from .history import HistoryIndex

            self._history = HistoryIndex.build(self.team, self.cfg)
        return self._history

    def _next_id(self) -> str:
        return f"T-{1001 + len(self.store.tickets(limit=10**6))}"

    # ---------------------------------------------------------------- tickets
    def to_ticket(self, row: dict) -> Ticket:
        return Ticket(
            row["id"], self.now, row["title"], row["body"], row["language"], row["severity"], row["customer_id"],
            category=row["category"], secondary_category=row["secondary_category"], complexity_level=row["complexity_level"],
            customer_tier=row["customer_tier"], category_confidence=row["category_confidence"] or 0.0,
            escalation_risk=self._repeat_contact(row["customer_id"], row["category"], exclude=row["id"]),
        )

    def _repeat_contact(self, customer_id: str, category: Optional[str], exclude: str = "") -> bool:
        """Same customer, same problem area, again: a strong sign the customer is frustrated."""
        return any(r["category"] == category and r["id"] != exclude for r in self.store.recent_customer_tickets(customer_id))

    def submit(
        self, title: str, body: str, severity: str = "B", customer_id: str = "C100", language: Optional[str] = None,
        customer_tier: Optional[str] = None, source: str = "console", actor: str = "console", ticket_id: Optional[str] = None,
        auto_assign: bool = True,
    ) -> dict:
        ticket_id = ticket_id or self._next_id()
        pred = self.classifier.predict(title, body)
        lang = language or detect_language(f"{title} {body}")
        tier = customer_tier or tier_for(customer_id)
        sec = pred.extra.get("secondary_category") if pred.extra else None
        cx = pred.extra.get("complexity") if pred.extra else None
        row = {
            "id": ticket_id, "source": source, "title": title, "body": body, "language": lang, "severity": severity,
            "customer_id": customer_id, "customer_tier": tier, "category": pred.category,
            "secondary_category": sec if sec in CATEGORY_CODES and sec != pred.category else None,
            "complexity_level": cx if cx in ("low", "medium", "high") else None,
            "category_confidence": pred.confidence, "classifier": getattr(self.classifier, "name", "?"),
            "summary": pred.summary, "status": "new", "assignee": None,
        }
        t = self.to_ticket(row)
        self.store.save_ticket(row)
        self.store.audit(actor, "ticket_received", ticket_id, f"source={source}; category={pred.category}; confidence={pred.confidence:.2f}")
        decision = self.engine.decide(t, self.state, self.now)
        self._save_decision(t, decision)
        if decision.needs_review or decision.engineer_id is None or not auto_assign:
            self.store.update_ticket(ticket_id, status="pending_review")
            self.store.audit("system", "flagged_for_review", ticket_id, decision.note)
        else:
            self._assign(t, decision.engineer_id, actor="system", decision=decision)
        self.now += 1  # tickets arrive one working minute apart in the demo clock
        return self.ticket_view(ticket_id)

    def _save_decision(self, t: Ticket, d: AssignmentDecision) -> None:
        detail = {
            "candidates": [asdict(c) for c in d.candidates[:6]],
            "excluded": d.excluded,
            "relaxed": d.relaxed,
            "explanation": explain_cost(d, t, self.state),
        }
        self.store.save_decision(t.id, d.strategy, d.engineer_id, d.total_score, d.needs_review, d.note, detail)

    def _assign(self, t: Ticket, engineer_id: str, actor: str, decision: Optional[AssignmentDecision] = None, note: str = "") -> None:
        if engineer_id not in self.state.engineers:
            raise ValueError(f"unknown engineer {engineer_id!r}")
        decision = decision or self.engine.decide(t, self.state, self.now)
        self.state.on_assigned(engineer_id, t, self.now)
        engineer = self.state.engineers[engineer_id]
        reasons = explain_cost(decision, t, self.state) if decision.engineer_id == engineer_id else [
            f"Assigned by {actor}" + (f": {note}" if note else ""),
            f"System recommendation was {self.state.engineers[decision.engineer_id].name}" if decision.engineer_id else "No system recommendation",
        ]
        msg = compose_assignment_email(t, engineer, decision, self.state, classified_by="", summary=self.store.ticket(t.id).get("summary"), reasons=reasons)
        msg.cc = msg.cc if decision.needs_review and actor == "system" else None
        self.notifier.send(msg, t.id, engineer_id)
        self.store.save_notification(t.id, self.notifier_mode, msg.to_address, msg.cc, msg.subject, msg.body)
        self.store.update_ticket(t.id, status="assigned", assignee=engineer_id)
        self.store.audit(actor, "assigned", t.id, f"{engineer_id} ({engineer.name})" + (f"; {note}" if note else ""))

    def review(self, ticket_id: str, action: str, engineer_id: Optional[str] = None, actor: str = "TA", note: str = "") -> dict:
        """A human decision on a flagged ticket: approve the recommendation, override it, or reject (handle manually)."""
        row = self.store.ticket(ticket_id)
        if row is None:
            raise ValueError(f"unknown ticket {ticket_id!r}")
        if row["status"] == "assigned":
            raise ValueError(f"{ticket_id} is already assigned to {row['assignee']}")
        t = self.to_ticket(row)
        decision = self.engine.decide(t, self.state, self.now)
        if action == "approve":
            engineer_id = engineer_id or decision.engineer_id
            if engineer_id is None:
                raise ValueError("nothing to approve: no recommendation (category unknown); use override")
        elif action == "override":
            if not engineer_id:
                raise ValueError("override needs an engineer_id")
        elif action == "reject":
            self.store.save_review(ticket_id, action, None, actor, note)
            self.store.update_ticket(ticket_id, status="manual")
            self.store.audit(actor, "rejected", ticket_id, note)
            return self.ticket_view(ticket_id)
        else:
            raise ValueError("action must be approve, override or reject")
        self.store.save_review(ticket_id, action, engineer_id, actor, note)
        self._assign(t, engineer_id, actor=actor, decision=decision, note=note)
        return self.ticket_view(ticket_id)

    # ---------------------------------------------------------------- reads
    def ticket_view(self, ticket_id: str) -> dict:
        row = self.store.ticket(ticket_id)
        if row is None:
            raise ValueError(f"unknown ticket {ticket_id!r}")
        return {
            **row,
            "decisions": self.store.decisions(ticket_id),
            "reviews": self.store.reviews(ticket_id),
            "agent_runs": self.store.agent_runs(ticket_id),
            "notifications": self.store.notifications(ticket_id),
            "sla_minutes": SEVERITY_SLA_MINUTES[row["severity"]],
        }

    def score_candidates(self, ticket_id: str, top: int = 5) -> dict:
        row = self.store.ticket(ticket_id)
        if row is None:
            raise ValueError(f"unknown ticket {ticket_id!r}")
        t = self.to_ticket(row)
        d = self.engine.decide(t, self.state, self.now)
        return {
            "ticket_id": ticket_id, "category_used": t.category, "recommended": d.engineer_id, "needs_review": d.needs_review,
            "why_flagged": d.note, "excluded": d.excluded,
            "candidates": [{"engineer_id": c.engineer_id, "name": self.state.engineers[c.engineer_id].name,
                            "expected_cost_minutes": c.total, "breakdown": c.components} for c in d.candidates[:top]],
        }

    def score_with_category(self, ticket_id: str, category: str, top: int = 5) -> dict:
        """What would the engine do if the category were different? (the agent uses this to test a hypothesis)"""
        if category not in CATEGORY_CODES:
            raise ValueError(f"unknown category {category!r}")
        row = dict(self.store.ticket(ticket_id))
        row["category"] = category
        t = self.to_ticket(row)
        d = self.engine.decide(t, self.state, self.now)
        return {"category_used": category, "recommended": d.engineer_id,
                "candidates": [{"engineer_id": c.engineer_id, "name": self.state.engineers[c.engineer_id].name,
                                "expected_cost_minutes": c.total} for c in d.candidates[:top]]}

    def team_snapshot(self) -> list[dict]:
        out = []
        avg = self.state.team_average_recent_workload(self.now)
        for e in self.team:
            learned = {c: round(self.state.beliefs.success(e.id, c), 2) for c in CATEGORY_CODES if e.skill(c) >= 0.3}
            out.append({
                "id": e.id, "name": e.name, "languages": list(e.languages),
                "on_duty": self.state.is_available(e.id, self.now),
                "open_tickets": self.state.open_count(e.id), "max_concurrent": e.max_concurrent,
                "free_slots": self.state.free_slots(e.id),
                "wait_for_sev_b_min": round(self.state.projected_wait(e.id, "B", self.now)),
                "recent_workload_vs_team": round(self.state.recent_workload(e.id, self.now) / avg, 2) if avg else 0.0,
                "skills": {c: v for c, v in e.skills.items() if v >= 0.3},
                "learned_success": learned,
                "learning_goals": list(e.learning_goals),
            })
        return out

    def engineer_profile(self, engineer_id: str) -> dict:
        snap = {s["id"]: s for s in self.team_snapshot()}
        if engineer_id not in snap:
            raise ValueError(f"unknown engineer {engineer_id!r}")
        e = self.state.engineers[engineer_id]
        return {**snap[engineer_id], "open_categories": sorted(self.state.open_categories(engineer_id)),
                "all_skills": dict(e.skills), "observations": {c: self.state.beliefs.observations(engineer_id, c) for c in CATEGORY_CODES}}

    def similar_tickets(self, text: str, k: int = 5) -> list[dict]:
        return [{"title": p.title, "category": p.category, "category_name": CATEGORIES[p.category].name_en,
                 "resolved_by": p.resolver, "resolver_name": self.state.engineers[p.resolver].name,
                 "minutes": p.minutes, "was_handed_on": p.handed_on, "similarity": round(sim, 3)}
                for p, sim in self.history.similar(text, k)]

    def pending_reviews(self) -> list[dict]:
        return self.store.tickets(status="pending_review")
