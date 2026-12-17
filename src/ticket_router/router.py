"""The full pipeline for ONE incoming ticket:

    understand (classifier)  ->  decide (scoring engine)  ->  record  ->  notify (email)

This is what would run inside a webhook handler in production (see docs/graph-and-deployment.md).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .models import Ticket
from .notify import Notifier, compose_assignment_email
from .scoring import AssignmentDecision, ScoringEngine
from .state import TeamState
from .understanding.base import Prediction, TicketClassifier


@dataclass
class RoutingResult:
    ticket: Ticket
    prediction: Prediction
    decision: AssignmentDecision
    email_path: Optional[str]


class Router:
    def __init__(self, classifier: TicketClassifier, engine: ScoringEngine, notifier: Notifier) -> None:
        self.classifier = classifier
        self.engine = engine
        self.notifier = notifier

    def route(self, ticket: Ticket, team: TeamState, now: float) -> RoutingResult:
        pred = self.classifier.predict(ticket.title, ticket.body)
        ticket.category = pred.category  # may be None -> TA triage
        decision = self.engine.decide(ticket, team, now)
        email_path = None
        if decision.engineer_id is not None:
            team.on_assigned(decision.engineer_id, ticket, now)
            engineer = team.engineers[decision.engineer_id]
            msg = compose_assignment_email(
                ticket, engineer, decision, team,
                classified_by=self.classifier.name,
                classifier_confidence=pred.confidence,
                summary=pred.summary,
            )
            email_path = self.notifier.send(msg, ticket.id, engineer.id)
        return RoutingResult(ticket, pred, decision, email_path)
