"""v2 evaluation: how good is each ticket-understanding method, and does it matter?

Part 1 (offline accuracy): run every classifier on the hand-written evaluation set
        and compute accuracy, macro-F1, per-category F1, accuracy on hard cases,
        abstain rate, latency and token usage.
Part 2 (business impact): feed each classifier's confusion matrix into the v1
        simulator and measure reassignment rate, wait time and resolution time.
"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from typing import Optional

import numpy as np
from sklearn.metrics import f1_score

from .config import PROJECT_ROOT, AppConfig
from .data_gen import generate_training_set
from .experiments import aggregate, run_many
from .models import Engineer
from .taxonomy import CATEGORY_CODES
from .understanding.base import TicketClassifier
from .understanding.confusion import NONE_LABEL, ConfusionNoise, always_unknown, perfect_noise
from .understanding.keyword import KeywordClassifier
from .understanding.ml import TfidfClassifier

EVAL_SET = PROJECT_ROOT / "data" / "eval" / "labeled_tickets.jsonl"
HOLDOUT_SET = PROJECT_ROOT / "data" / "eval" / "holdout_tickets.jsonl"  # never used when editing prompts or rules


def load_eval_set(path: str | Path = EVAL_SET) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def build_classifiers(with_llm: bool = False, llm_kwargs: Optional[dict] = None) -> list[TicketClassifier]:
    classifiers: list[TicketClassifier] = [KeywordClassifier(), TfidfClassifier().fit(generate_training_set(1600, seed=123))]
    if with_llm:
        from .understanding.llm import LLMClassifier

        classifiers.append(LLMClassifier(**(llm_kwargs or {})))
    return classifiers


def evaluate_classifier(clf: TicketClassifier, rows: list[dict], verbose: bool = False) -> dict:
    preds = []
    t0 = time.time()
    for i, r in enumerate(rows, 1):
        p = clf.predict(r["title"], r["body"])
        preds.append(p)
        if verbose and i % 20 == 0:
            print(f"    {clf.name}: {i}/{len(rows)}")
    y_true = [r["category"] for r in rows]
    y_pred = [p.category or NONE_LABEL for p in preds]
    correct = np.array([a == b for a, b in zip(y_true, y_pred)])
    hard = np.array([r["difficulty"] == "hard" for r in rows])
    by_trap = {}
    for trap in sorted({r["trap"] for r in rows if r["trap"]}):
        mask = np.array([r["trap"] == trap for r in rows])
        by_trap[trap] = float(correct[mask].mean())
    by_lang = {lang: float(correct[np.array([r["language"] == lang for r in rows])].mean()) for lang in ("en", "zh")}

    confusion: dict[str, dict[str, int]] = {c: {} for c in CATEGORY_CODES}
    for t, p in zip(y_true, y_pred):
        confusion[t][p] = confusion[t].get(p, 0) + 1

    per_cat_f1 = f1_score(y_true, y_pred, labels=CATEGORY_CODES, average=None, zero_division=0)
    # Cached LLM answers keep the latency measured when the call was made, like their token counts.
    measured = [p for p in preds if p.error is None and p.latency_ms is not None]
    return {
        "name": clf.name,
        "n": len(rows),
        "accuracy": float(correct.mean()),
        "macro_f1": float(f1_score(y_true, y_pred, labels=CATEGORY_CODES, average="macro", zero_division=0)),
        "accuracy_easy": float(correct[~hard].mean()) if (~hard).any() else None,
        "accuracy_hard": float(correct[hard].mean()),
        "accuracy_by_trap": by_trap,
        "accuracy_by_language": by_lang,
        "per_category_f1": {c: float(f) for c, f in zip(CATEGORY_CODES, per_cat_f1)},
        "abstain_rate": float(np.mean([p.category is None and p.error is None for p in preds])),
        "error_count": int(sum(p.error is not None for p in preds)),
        "first_error": next((p.error for p in preds if p.error), None),
        "latency_ms_mean": float(np.mean([p.latency_ms for p in measured])) if measured else None,
        "latency_ms_p90": float(np.percentile([p.latency_ms for p in measured], 90)) if measured else None,
        "input_tokens_total": int(sum(p.input_tokens for p in preds)),
        "output_tokens_total": int(sum(p.output_tokens for p in preds)),
        "cached_count": int(sum(p.cached for p in preds)),
        "wall_seconds": round(time.time() - t0, 2),
        "confusion": confusion,
        "predictions": [
            {
                "id": r["id"], "language": r["language"], "difficulty": r["difficulty"], "trap": r["trap"],
                "title": r["title"], "true": r["category"], "pred": p.category, "confidence": p.confidence,
                "summary": p.summary, "error": p.error,
            }
            for r, p in zip(rows, preds)
        ],
    }


def run_v2_eval(with_llm: bool = False, verbose: bool = True, llm_kwargs: Optional[dict] = None) -> dict:
    rows = load_eval_set()
    log = print if verbose else (lambda *a, **k: None)
    results = {"eval_set": str(EVAL_SET.relative_to(PROJECT_ROOT)), "n": len(rows), "classifiers": {}}
    # sanity check of the ML baseline on data that looks like its training data
    ml_in_dist = TfidfClassifier().fit(generate_training_set(1600, seed=123))
    test = generate_training_set(400, seed=999)
    results["tfidf_in_distribution_accuracy"] = float(np.mean([ml_in_dist.predict(r["title"], r["body"]).category == r["category"] for r in test]))
    holdout = load_eval_set(HOLDOUT_SET)
    results["holdout_set"] = str(HOLDOUT_SET.relative_to(PROJECT_ROOT))
    results["holdout"] = {}
    for clf in build_classifiers(with_llm, llm_kwargs):
        log(f"[eval] {clf.name} on {len(rows)} tickets ...")
        res = evaluate_classifier(clf, rows, verbose=verbose)
        results["classifiers"][clf.name] = res
        log(f"    accuracy {res['accuracy']:.1%}  hard {res['accuracy_hard']:.1%}  macro-F1 {res['macro_f1']:.3f}"
            + (f"  errors {res['error_count']} (first: {res['first_error']})" if res["error_count"] else ""))
        log(f"[eval] {clf.name} on {len(holdout)} held-out tickets ...")
        h = evaluate_classifier(clf, holdout, verbose=verbose)
        results["holdout"][clf.name] = h
        log(f"    held-out accuracy {h['accuracy']:.1%}  macro-F1 {h['macro_f1']:.3f}"
            + (f"  errors {h['error_count']}" if h["error_count"] else ""))
    return results


def combined_confusion(eval_results: dict, name: str) -> dict[str, dict[str, int]]:
    """Main set + held-out set together: more tickets, steadier error rates for the simulator."""
    out: dict[str, dict[str, int]] = {}
    for part in (eval_results["classifiers"].get(name), eval_results.get("holdout", {}).get(name)):
        if not part:
            continue
        for t, row in part["confusion"].items():
            for p_, n in row.items():
                out.setdefault(t, {})[p_] = out.setdefault(t, {}).get(p_, 0) + n
    return out


def write_predictions_csv(results: dict, path: Path) -> None:
    names = list(results["classifiers"])
    first = results["classifiers"][names[0]]["predictions"]
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig so Excel shows Chinese correctly
        w = csv.writer(f)
        w.writerow(["id", "language", "difficulty", "trap", "title", "true"] + [f"pred_{n}" for n in names])
        for i, row in enumerate(first):
            w.writerow([row["id"], row["language"], row["difficulty"], row["trap"] or "", row["title"], row["true"]]
                       + [results["classifiers"][n]["predictions"][i]["pred"] or "(abstain)" for n in names])


def run_v2_impact(team: list[Engineer], cfg: AppConfig, eval_results: dict, seeds: Optional[list[int]] = None, verbose: bool = True) -> dict:
    """Weighted strategy + each classifier's real mistakes, replayed in the simulator."""
    seeds = seeds or list(range(1, cfg.sim.seeds + 1))
    log = print if verbose else (lambda *a, **k: None)
    scenarios: dict[str, callable] = {"oracle (perfect categories)": perfect_noise}
    for name, res in eval_results["classifiers"].items():
        if res["error_count"] == res["n"]:
            continue  # this classifier never answered (e.g. missing API key)
        scenarios[name] = (lambda m=combined_confusion(eval_results, name): ConfusionNoise(m))
    scenarios["manual TA triage for every ticket"] = always_unknown
    out = {"tickets_per_day": cfg.sim.tickets_per_day, "seeds": seeds, "ta_triage_minutes": cfg.sim.ta_triage_minutes, "scenarios": {}, "classifier_stats": {}}
    for name, res in eval_results["classifiers"].items():
        parts = [res] + ([eval_results["holdout"][name]] if name in eval_results.get("holdout", {}) else [])
        n = sum(p_["n"] for p_ in parts)
        acc = sum(p_["accuracy"] * p_["n"] for p_ in parts) / n
        abst = sum(p_["abstain_rate"] * p_["n"] for p_ in parts) / n
        out["classifier_stats"][name] = {"accuracy": acc, "abstain_rate": abst, "wrong_rate": 1.0 - acc - abst, "n": n}
    for label, factory in scenarios.items():
        log(f"[impact] {label} ...")
        runs, _ = run_many(team, cfg, "weighted", seeds, category_noise_factory=factory)
        out["scenarios"][label] = aggregate(runs)
    return out
