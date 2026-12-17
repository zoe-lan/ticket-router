"""Tests for v2 ticket understanding. No network: the LLM client is faked."""

import json
import random
from collections import Counter
from types import SimpleNamespace

from ticket_router.data_gen import generate_training_set
from ticket_router.evaluation import load_eval_set
from ticket_router.taxonomy import CATEGORY_CODES
from ticket_router.understanding.confusion import ConfusionNoise
from ticket_router.understanding.keyword import KeywordClassifier
from ticket_router.understanding.llm import LLMClassifier, TicketUnderstanding
from ticket_router.understanding.ml import TfidfClassifier


def test_keyword_obvious_cases_and_abstain():
    kw = KeywordClassifier()
    assert kw.predict("VPN keeps disconnecting", "").category == "network_connectivity"
    assert kw.predict("申请退款", "上周取消了订阅").category == "billing_license"
    assert kw.predict("Something is off", "It just doesn't work since Friday.").category is None


def test_tfidf_learns_templates():
    rows = generate_training_set(800, seed=1)
    clf = TfidfClassifier().fit(rows)
    test = generate_training_set(100, seed=2)
    acc = sum(clf.predict(r["title"], r["body"]).category == r["category"] for r in test) / len(test)
    assert acc > 0.9


def test_eval_set_is_balanced_and_valid():
    rows = load_eval_set()
    assert len(rows) == 96
    assert Counter(r["category"] for r in rows) == {c: 12 for c in CATEGORY_CODES}
    assert Counter(r["language"] for r in rows) == {"en": 48, "zh": 48}
    assert all(r["difficulty"] in {"easy", "hard"} for r in rows)
    assert len({r["id"] for r in rows}) == 96


# ----------------------------------------------------------------- LLM (faked)
OUT = TicketUnderstanding(
    category="network_connectivity", secondary_category=None, language="en", severity_suggestion="B",
    complexity="medium", error_codes=[], summary="VPN drops.", confidence=0.9,
)


class FakeAnthropic:
    def __init__(self):
        self.calls = 0
        self.messages = SimpleNamespace(parse=self._parse)

    def _parse(self, **kwargs):
        self.calls += 1
        assert kwargs["output_format"] is TicketUnderstanding
        assert "<ticket>" in kwargs["messages"][0]["content"]
        return SimpleNamespace(parsed_output=OUT, usage=SimpleNamespace(input_tokens=500, output_tokens=60))


class FakeOpenAI:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(parse=self._parse))

    def _parse(self, **kwargs):
        assert kwargs["response_format"] is TicketUnderstanding
        msg = SimpleNamespace(parsed=OUT)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=SimpleNamespace(prompt_tokens=520, completion_tokens=61))


def test_llm_anthropic_path_and_cache(tmp_path):
    fake = FakeAnthropic()
    clf = LLMClassifier(provider="anthropic", model="test-model", client=fake, cache_dir=tmp_path)
    p1 = clf.predict("VPN drops", "every minute")
    p2 = clf.predict("VPN drops", "every minute")
    assert p1.category == "network_connectivity" and p1.input_tokens == 500 and not p1.cached
    assert p2.cached and fake.calls == 1  # second call served from cache
    assert json.loads(next(tmp_path.glob("*.json")).read_text())["output"]["category"] == "network_connectivity"


def test_llm_openai_path(tmp_path):
    clf = LLMClassifier(provider="openai", model="test-model", client=FakeOpenAI(), cache_dir=tmp_path)
    p = clf.predict("VPN drops", "every minute")
    assert p.category == "network_connectivity" and p.output_tokens == 61


def test_llm_failure_is_recorded_not_raised(tmp_path):
    def boom(**kwargs):
        raise RuntimeError("no network")

    fake = SimpleNamespace(messages=SimpleNamespace(parse=boom))
    p = LLMClassifier(provider="anthropic", model="m", client=fake, cache_dir=tmp_path).predict("t", "b")
    assert p.category is None and "no network" in p.error


def test_system_prompt_lists_every_category_and_guards_against_injection(tmp_path):
    prompt = LLMClassifier(provider="anthropic", model="m", client=FakeAnthropic(), cache_dir=tmp_path).system_prompt
    assert all(c in prompt for c in CATEGORY_CODES)
    assert "untrusted" in prompt


def test_confusion_noise_follows_the_matrix():
    noise = ConfusionNoise({"identity_access": {"identity_access": 3, "none": 1}})
    rng = random.Random(0)
    draws = Counter(noise("identity_access", rng) for _ in range(4000))
    assert 0.7 < draws["identity_access"] / 4000 < 0.8
    assert 0.2 < draws[None] / 4000 < 0.3
    assert noise("billing_license", rng) == "billing_license"  # no evidence -> assume correct
