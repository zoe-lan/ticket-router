"""v3: how good is the exception agent? (needs an Anthropic API key)

Scenario set: the hard, ambiguous tickets from the held-out set (multi-issue,
misleading keywords, no keywords). For each one we ask:

  - "acceptable" engineers = the engine's top 3 when it is told the TRUE category
    (information the agent does not have);
  - did the plain engine (using the base classifier's category) pick an acceptable person?
  - did the agent?
  - did the agent name the right root category?
  - when the base classifier was WRONG, did the agent catch it? (the agent's real job)
  - when the base classifier was RIGHT, did the agent talk itself out of it? (the risk)
  - how many tool calls, tokens and seconds did it take?

The base classifier matters. With the LLM classifier the engine is already right on
these 16 tickets, so the test cannot show whether the agent adds anything. With the
cheap TF-IDF classifier the engine makes real mistakes, so the test shows whether the
agent catches them. Run both and report both.

This mirrors how agents are evaluated in practice: a fixed scenario set, a clear
definition of "good", and cost/latency next to quality.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from statistics import mean
from typing import Any

from .config import AppConfig
from .evaluation import HOLDOUT_SET, load_eval_set
from .models import Engineer
from .notify import OutboxNotifier
from .service import RouterService
from .store import Store

SEVERITIES = ["B", "C", "B", "A", "B", "C"]
BASES = ("tfidf", "llm", "keyword")
BASE_LABELS = {"tfidf": "TF-IDF classifier (cheap, local)", "llm": "LLM classifier", "keyword": "keyword rules"}


def make_base_classifier(base: str):
    if base == "llm":
        from .understanding.llm import LLMClassifier

        return LLMClassifier()
    if base == "keyword":
        from .understanding.keyword import KeywordClassifier

        return KeywordClassifier()
    if base == "tfidf":
        from .data_gen import generate_training_set
        from .understanding.ml import TfidfClassifier

        return TfidfClassifier().fit(generate_training_set(1600, seed=123))
    raise ValueError(f"unknown base classifier {base!r}; choose from {BASES}")


def run_agent_eval(team: list[Engineer], cfg: AppConfig, out_dir: Path, limit: int = 16, verbose: bool = True,
                   base: str = "tfidf", llm: Any = None) -> Path:
    from .agent import ExceptionAgent

    rows = [r for r in load_eval_set(HOLDOUT_SET) if r["trap"] in ("multi_issue", "misleading_keywords", "no_keywords")][:limit]
    svc = RouterService(cfg, team, store=Store(), classifier=make_base_classifier(base),
                        notifier=OutboxNotifier(out_dir / "_agent_eval_outbox"))
    agent = ExceptionAgent(svc, llm=llm)
    results = []
    for i, r in enumerate(rows):
        tid = f"AE-{i + 1:02d}"
        svc.submit(r["title"], r["body"], severity=SEVERITIES[i % len(SEVERITIES)], customer_id=f"C{40 + i:03d}",
                   language=r["language"], ticket_id=tid, auto_assign=False)
        engine_pick = svc.score_candidates(tid)["recommended"]
        acceptable = [c["engineer_id"] for c in svc.score_with_category(tid, r["category"], top=3)["candidates"]]
        run = agent.investigate(tid)
        p = run["proposal"]
        results.append({
            "id": tid, "source_id": r["id"], "title": r["title"], "trap": r["trap"], "true_category": r["category"],
            "classifier_category": svc.store.ticket(tid)["category"], "agent_category": p.get("category"),
            "acceptable": acceptable, "engine_pick": engine_pick, "agent_pick": p.get("engineer_id"),
            "engine_ok": engine_pick in acceptable, "agent_ok": p.get("engineer_id") in acceptable,
            "agent_category_ok": p.get("category") == r["category"], "proposal_source": p.get("source"),
            "tool_calls": len([t for t in run["trace"] if t["tool"] != "propose_assignment"]),
            "input_tokens": run["input_tokens"], "output_tokens": run["output_tokens"], "seconds": run["seconds"],
            "reasoning": p.get("reasoning", ""),
        })
        if verbose:
            x = results[-1]
            print(f"  {tid} classifier_ok={x['classifier_category'] == x['true_category']} "
                  f"engine_ok={x['engine_ok']} agent_ok={x['agent_ok']} tools={x['tool_calls']} {x['seconds']}s")
    out_dir.mkdir(parents=True, exist_ok=True)
    data = {"base": base, "date": dt.date.today().isoformat(), "results": results}
    (out_dir / f"v3_agent_eval_{base}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    from .reporting import write_agent_eval_figure

    write_agent_eval_figure(data, out_dir / "figures" / f"v3_agent_eval_{base}.png")
    path = out_dir / f"v3_agent_eval_{base}.md"
    path.write_text(render_agent_eval(data), encoding="utf-8")
    return path


def _pct(xs: list) -> str:
    return f"{mean(xs):.0%}" if xs else "-"


def render_agent_eval(data: dict) -> str:
    """Markdown report from the saved JSON (so a past run can be re-rendered without new API calls)."""
    results, base = data["results"], data.get("base", "llm")
    label = BASE_LABELS.get(base, base)
    n = len(results)
    wrong = [x for x in results if x["classifier_category"] != x["true_category"]]
    right = [x for x in results if x["classifier_category"] == x["true_category"]]
    fixed_cat = sum(x["agent_category_ok"] for x in wrong)
    rescued = sum((not x["engine_ok"]) and x["agent_ok"] for x in results)
    broke = sum(x["engine_ok"] and not x["agent_ok"] for x in results)
    talked_out = sum(not x["agent_category_ok"] for x in right)
    L = [
        f"# v3 exception agent evaluation (base classifier: {label})",
        "",
        f"> Generated by `python -m ticket_router agent-eval --base {base}` ({data.get('date', '')}). "
        "The agent model is set in `config/default.yaml` (`llm.agent_model`). "
        "Method: [`docs/exception-agent.md`](../docs/exception-agent.md).",
        "",
        f"Scenarios: the {n} most ambiguous tickets in the held-out set (two issues in one ticket, misleading keywords, no keywords). "
        "An **acceptable** engineer is one of the engine's top three when the engine is told the **true** category "
        "(the agent never sees the true category).",
        "",
        f"**Engine only** = the {label} picks the category and the expected-cost engine picks the person. "
        "**Engine + agent** = the agent gets the same information, investigates with its tools, and proposes an assignment.",
        "",
        f"![agent evaluation](figures/v3_agent_eval_{base}.png)",
        "",
        "| Metric | Engine only | Engine + agent |",
        "|---|---|---|",
        f"| Picked an acceptable engineer | {_pct([x['engine_ok'] for x in results])} | {_pct([x['agent_ok'] for x in results])} |",
        f"| Identified the true category | {_pct([x['classifier_category'] == x['true_category'] for x in results])} (classifier) | "
        f"{_pct([x['agent_category_ok'] for x in results])} |",
        f"| Mean tool calls | - | {mean(x['tool_calls'] for x in results):.1f} |",
        f"| Mean latency | - | {mean(x['seconds'] for x in results):.1f} s |",
        f"| Mean tokens (in / out) | - | {mean(x['input_tokens'] for x in results):.0f} / {mean(x['output_tokens'] for x in results):.0f} |",
        f"| Fell back to the engine (no valid proposal) | - | {sum(x['proposal_source'] == 'fallback' for x in results)} |",
        "",
        "## Does the agent actually help?",
        "",
        f"- Tickets the classifier got wrong (or abstained on): **{len(wrong)}**. The agent corrected the category on **{fixed_cat}** of them.",
        f"- Engine picked a wrong person, agent picked an acceptable one (rescued): **{rescued}**.",
        f"- Engine picked an acceptable person, agent picked a wrong one (made it worse): **{broke}**.",
        f"- Classifier was right, agent changed it to another category: **{talked_out}**.",
        "",
    ]
    if not wrong:
        L += ["> Note: the classifier made no mistakes on this set, so this run **cannot show whether the agent catches errors**; "
              "it only shows that the agent does not break correct answers. Run `--base tfidf` to test error correction.", ""]
    L += [
        "## Per-ticket results",
        "",
        "| ID | Trap | Title | True category | Classifier | Agent's category | Engine pick | Agent pick | Acceptable |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for x in results:
        L.append(f"| {x['id']} | {x['trap']} | {x['title']} | {x['true_category']} | {x['classifier_category'] or 'abstain'} | "
                 f"{x['agent_category']} | {x['engine_pick'] or '-'} {'✓' if x['engine_ok'] else '✗'} | "
                 f"{x['agent_pick']} {'✓' if x['agent_ok'] else '✗'} | {', '.join(x['acceptable'])} |")
    L += ["", "Cost per agent run = tokens × the provider's current price. The agent only handles flagged exceptions, "
          "so total cost is bounded by the exception rate.", ""]
    return "\n".join(L)
