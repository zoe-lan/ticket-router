"""End-to-end: the demo routes every sample ticket and writes one email each."""

from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.demo import run_demo
from ticket_router.models import load_team


def test_demo_with_correct_categories(tmp_path, capsys):
    team = load_team(DEFAULT_TEAM)
    results = run_demo(team, load_config(), classifier="oracle", outbox=tmp_path)
    assert len(results) == 6
    assert len(list(tmp_path.glob("*.md"))) == 6
    by_id = {r.ticket.id: r for r, _ in results}
    assert by_id["T-1002"].decision.engineer_id == "e02"  # Sev A network: the only free zh-speaking expert
    assert all(r.decision.engineer_id != "e05" for r, _ in results)  # Jason is out of office
    email = (tmp_path / "T-1002__e02.md").read_text(encoding="utf-8")
    assert "Why you:" in email and "Sev A" in email


def test_demo_keyword_sends_unknown_ticket_to_ta(tmp_path, capsys):
    team = load_team(DEFAULT_TEAM)
    results = run_demo(team, load_config(), classifier="keyword", outbox=tmp_path)
    unknown = [r for r, _ in results if r.prediction.category is None]
    assert unknown and all(r.decision.engineer_id is None and r.decision.needs_review for r in unknown)
