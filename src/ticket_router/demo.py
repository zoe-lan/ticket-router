"""Demo: route a handful of new tickets end to end and write the emails to outbox/."""

from __future__ import annotations

from pathlib import Path

import yaml

from .config import PROJECT_ROOT, AppConfig
from .data_gen import generate_training_set
from .models import Engineer, Ticket
from .notify import OutboxNotifier
from .router import Router
from .state import TeamState
from .taxonomy import MINUTES_PER_DAY
from .understanding.base import OracleClassifier

DATA = PROJECT_ROOT / "data"


def build_demo_state(team: list[Engineer], path: Path = DATA / "demo_state.yaml") -> tuple[TeamState, float]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    today = int(raw["today"])
    now = today * MINUTES_PER_DAY + float(raw["minute_of_day"])
    state = TeamState(team, oof_days={e: {today} for e in raw.get("out_of_office_today", [])})
    for i, item in enumerate(raw.get("open_tickets", [])):
        t = Ticket(f"OPEN-{i:03d}", now, "(existing work)", "", "en", item["severity"], "C000", category=item["category"])
        started = item.get("started_minutes_ago")
        assigned_at = now - (started or 0) - 5
        state.on_assigned(item["engineer"], t, assigned_at)
        if started is not None:
            state.on_started(item["engineer"], t.id, now - started)
    for e_id, customers in (raw.get("recent_customers") or {}).items():
        for c in customers:
            state.runtime[e_id].customers[c] = now - 60
    return state, now


def load_sample_tickets(now: float, path: Path = DATA / "sample_tickets.yaml") -> list[tuple[Ticket, str]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    out = []
    for item in raw["tickets"]:
        t = Ticket(item["id"], now, item["title"], item["body"], item["language"], item["severity"], item["customer_id"])
        out.append((t, item["expected_category"]))
    return out


def make_classifier(kind: str, samples: list[tuple[Ticket, str]]):
    if kind == "keyword":
        from .understanding.keyword import KeywordClassifier

        return KeywordClassifier()
    if kind == "ml":
        from .understanding.ml import TfidfClassifier

        return TfidfClassifier().fit(generate_training_set(1600, seed=123))
    if kind == "llm":
        from .understanding.llm import LLMClassifier

        return LLMClassifier()
    if kind == "oracle":
        return OracleClassifier({(t.title, t.body): cat for t, cat in samples})
    raise ValueError(f"unknown classifier {kind!r}")


def run_demo(team: list[Engineer], cfg: AppConfig, classifier: str = "keyword", outbox: Path = PROJECT_ROOT / "outbox") -> list:
    for old in Path(outbox).glob("*.md"):
        old.unlink()
    state, now = build_demo_state(team)
    samples = load_sample_tickets(now)
    router = Router(make_classifier(classifier, samples), cfg.engine(), OutboxNotifier(outbox))
    results = []
    print(f"\nRouting {len(samples)} new tickets with the '{router.classifier.name}' classifier")
    print("Jason (e05) is out of office today; Lina (e01) already has 4 open tickets.\n")
    header = f"{'ticket':8} {'sev':3} {'category seen by router':26} {'ok?':4} {'assigned to':14} {'score':5}  review"
    print(header)
    print("-" * len(header))
    for ticket, expected in samples:
        r = router.route(ticket, state, now)
        results.append((r, expected))
        cat = r.prediction.category or "(unknown -> TA)"
        ok = "yes" if r.prediction.category == expected else "NO"
        who = state.engineers[r.decision.engineer_id].name if r.decision.engineer_id else "TA queue"
        score = f"{r.decision.total_score:.2f}" if r.decision.total_score is not None else "  -  "
        review = "TA review" if r.decision.needs_review else ""
        print(f"{ticket.id:8} {ticket.severity:3} {cat:26} {ok:4} {who:14} {score:5}  {review}")
    print(f"\nEmails written to {outbox}/ (open the .md files to read them).")
    return results
