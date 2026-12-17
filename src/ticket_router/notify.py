"""Notifications. v1 writes emails to files; v4 swaps in Microsoft Graph sendMail.

Everything that sends a message implements the same tiny interface (`Notifier`).
That is what lets someone clone this repo and run it with no Microsoft 365 tenant.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol

from .models import Engineer, Ticket
from .scoring import AssignmentDecision, explain
from .state import TeamState
from .taxonomy import CATEGORIES, SEVERITY_SLA_MINUTES


@dataclass
class EmailMessage:
    to_name: str
    to_address: str
    subject: str
    body: str
    cc: Optional[str] = None


class Notifier(Protocol):
    def send(self, message: EmailMessage, ticket_id: str, engineer_id: str) -> Optional[str]: ...


def compose_assignment_email(
    ticket: Ticket,
    engineer: Engineer,
    decision: AssignmentDecision,
    team: TeamState,
    classified_by: str = "",
    classifier_confidence: Optional[float] = None,
    summary: Optional[str] = None,
    ta_address: str = "ta-queue@example.com",
    reasons: Optional[list[str]] = None,
) -> EmailMessage:
    first = engineer.name.split()[0]
    cat = CATEGORIES[ticket.category].name_en if ticket.category else "Unknown"
    detected = f" (detected by {classified_by}" + (f", confidence {classifier_confidence:.2f}" if classifier_confidence is not None else "") + ")" if classified_by else ""
    reasons = "\n".join(f"  - {r}" for r in (reasons if reasons is not None else explain(decision, ticket, team)))
    review = (
        "\nA Technical Advisor is copied because the system was not fully confident about this match.\n"
        if decision.needs_review
        else ""
    )
    body = f"""Hi {first},

A new ticket has been assigned to you.

  Ticket:    {ticket.id}  (Sev {ticket.severity}, language: {ticket.language}, customer {ticket.customer_id})
  Title:     {ticket.title}
  Category:  {cat}{detected}
  Start by:  within {SEVERITY_SLA_MINUTES[ticket.severity]:.0f} working minutes (first-response SLA)
{('  Summary:   ' + summary + chr(10)) if summary else ''}
Why you:
{reasons}
{review}
Not the right person? Reply "decline" and the ticket goes back to the queue.

-- Ticket Router (automated message)
"""
    return EmailMessage(
        to_name=engineer.name,
        to_address=engineer.email,
        subject=f"[Sev {ticket.severity}] {ticket.id} assigned to you: {ticket.title}",
        body=body,
        cc=ta_address if decision.needs_review else None,
    )


class ConsoleNotifier:
    def send(self, message: EmailMessage, ticket_id: str, engineer_id: str) -> Optional[str]:
        print(f"To: {message.to_name} <{message.to_address}>")
        if message.cc:
            print(f"Cc: {message.cc}")
        print(f"Subject: {message.subject}\n\n{message.body}")
        return None


class OutboxNotifier:
    """Writes each email as a Markdown file into outbox/, so you can open and read it."""

    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)

    def send(self, message: EmailMessage, ticket_id: str, engineer_id: str) -> Optional[str]:
        path = self.folder / f"{ticket_id}__{engineer_id}.md"
        header = f"**To:** {message.to_name} <{message.to_address}>  \n"
        if message.cc:
            header += f"**Cc:** {message.cc}  \n"
        header += f"**Subject:** {message.subject}\n\n"
        path.write_text(header + "```text\n" + message.body + "```\n", encoding="utf-8")
        return str(path)
