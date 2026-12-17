"""The exception agent, driven by a scripted fake model (no API key, no network)."""

from typing import Any

import pytest
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from ticket_router.agent import ExceptionAgent
from ticket_router.config import DEFAULT_TEAM, load_config
from ticket_router.models import load_team
from ticket_router.notify import OutboxNotifier
from ticket_router.service import RouterService
from ticket_router.understanding.keyword import KeywordClassifier


class ScriptedChatModel(BaseChatModel):
    """Returns pre-written AI messages in order (the last one repeats)."""

    script: list
    i: int = 0

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedChatModel":
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        msg = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return ChatResult(generations=[ChatGeneration(message=msg)])

    @property
    def _llm_type(self) -> str:
        return "scripted"


def call(name, args, i):
    return {"name": name, "args": args, "id": f"call_{i}", "type": "tool_call"}


@pytest.fixture
def service(tmp_path):
    svc = RouterService(load_config(), load_team(DEFAULT_TEAM), classifier=KeywordClassifier(), notifier=OutboxNotifier(tmp_path))
    svc.submit("Orders no longer reach our warehouse", "New orders used to appear automatically. Since last night nothing arrives.",
               severity="B", customer_id="C088", language="en", ticket_id="T-1", auto_assign=False)
    return svc


def test_agent_investigates_proposes_and_waits_for_the_ta(service):
    model = ScriptedChatModel(script=[
        AIMessage("", tool_calls=[call("score_candidates", {"ticket_id": "T-1"}, 1)]),
        AIMessage("", tool_calls=[call("find_similar_tickets", {"query": "orders not arriving warehouse sync", "k": 3}, 2)]),
        AIMessage("", tool_calls=[call("propose_assignment", {"engineer_id": "e07", "category": "api_integration",
                                                              "reasoning": "Integration failure; Arjun solved similar ones.", "confidence": 0.8}, 3)]),
    ])
    agent = ExceptionAgent(service, llm=model)
    out = agent.investigate("T-1")
    assert out["proposal"]["engineer_id"] == "e07" and out["proposal"]["source"] == "agent"
    assert [t["tool"] for t in out["trace"]] == ["score_candidates", "find_similar_tickets", "propose_assignment"]
    assert out["waiting_for_review"] and service.store.ticket("T-1")["status"] == "pending_review"  # nothing assigned yet
    result = agent.resume("T-1", "approve", actor="TA Lisa")
    assert result == {"status": "assigned", "assignee": "e07"}
    assert any(a["action"] == "assigned" and a["actor"] == "TA Lisa" for a in service.store.audit_log())


def test_invalid_proposal_is_rejected_and_retried(service):
    model = ScriptedChatModel(script=[
        AIMessage("", tool_calls=[call("propose_assignment", {"engineer_id": "e05", "category": "api_integration",
                                                              "reasoning": "Jason is the best.", "confidence": 0.9}, 1)]),
        AIMessage("", tool_calls=[call("propose_assignment", {"engineer_id": "e04", "category": "api_integration",
                                                              "reasoning": "David instead.", "confidence": 0.7}, 2)]),
    ])
    out = ExceptionAgent(service, llm=model).investigate("T-1")
    assert out["proposal"]["engineer_id"] == "e04"  # Jason (e05) is out of office in the demo state
    assert any("REJECTED" in r for t in out["trace"] for r in t.get("results", []))


def test_model_that_never_proposes_falls_back_to_the_engine(service):
    model = ScriptedChatModel(script=[AIMessage("I think it is an API problem.")])
    out = ExceptionAgent(service, llm=model, max_steps=2).investigate("T-1")
    assert out["proposal"]["source"] == "fallback"


def test_ta_can_override_the_agent(service):
    model = ScriptedChatModel(script=[AIMessage("", tool_calls=[call("propose_assignment", {
        "engineer_id": "e07", "category": "api_integration", "reasoning": "x", "confidence": 0.6}, 1)])])
    agent = ExceptionAgent(service, llm=model)
    agent.investigate("T-1")
    assert agent.resume("T-1", "override", engineer_id="e04")["assignee"] == "e04"


def test_agent_eval_counts_rescues_against_a_weak_base_classifier(tmp_path):
    """The eval runs end to end with a scripted model and reports rescues separately."""
    from ticket_router.agent_eval import render_agent_eval, run_agent_eval

    # The scripted agent always proposes Sophie for identity_access: right for identity tickets, wrong elsewhere.
    model = ScriptedChatModel(script=[
        AIMessage("", tool_calls=[call("propose_assignment", {"engineer_id": "e06", "category": "identity_access",
                                                              "reasoning": "Looks like an account problem.", "confidence": 0.7}, 1)]),
    ])
    path = run_agent_eval(load_team(DEFAULT_TEAM), load_config(), tmp_path, limit=4, verbose=False, base="keyword", llm=model)
    assert path.name == "v3_agent_eval_keyword.md"
    import json
    data = json.loads((tmp_path / "v3_agent_eval_keyword.json").read_text(encoding="utf-8"))
    assert data["base"] == "keyword" and len(data["results"]) == 4
    md = render_agent_eval(data)
    assert "Does the agent actually help?" in md and "rescued" in md
