"""Turn experiment results into charts (PNG) and readable Markdown reports."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # draw to files, no window needed
import matplotlib.pyplot as plt  # noqa: E402

from .models import Engineer  # noqa: E402

# One fixed colour per strategy, used in every chart (colour follows the entity).
STRATEGY_COLORS = {
    "weighted": "#257de0",
    "skill_only": "#f47230",
    "least_loaded": "#00b894",
    "round_robin": "#f2a600",
    "random": "#ee7fac",
}
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXT = "#191919"
MUTED = "#666666"
GRID = "#e6e6e6"

METRIC_LABELS = {
    "wait_p90": "P90 wait (min)",
    "wait_mean": "Mean wait (min)",
    "sla_breach_rate": "SLA breach rate",
    "sla_breach_rate_sev_a": "Sev A breach rate",
    "resolution_mean": "Mean resolution (min)",
    "reassign_rate": "Reassignment rate",
    "avg_final_skill": "Avg skill of final handler",
    "workload_gini": "Workload Gini",
    "workload_max_over_mean": "Busiest / average",
    "total_busy_hours": "Team hours used",
    "review_rate": "Share needing TA review",
    "ta_triage_rate": "Share needing manual triage",
}
PERCENT_METRICS = {"sla_breach_rate", "sla_breach_rate_sev_a", "reassign_rate", "review_rate", "ta_triage_rate"}


def _style(ax) -> None:
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#bbbbbb")
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.title.set_color(TEXT)


def fmt(metric: str, value: float, std: float | None = None) -> str:
    if metric in PERCENT_METRICS:
        s = f"{value * 100:.1f}%"
        return s if std is None else f"{s} ± {std * 100:.1f}"
    if metric in {"avg_final_skill", "workload_gini", "workload_max_over_mean"}:
        s = f"{value:.2f}"
        return s if std is None else f"{s} ± {std:.2f}"
    s = f"{value:.0f}"
    return s if std is None else f"{s} ± {std:.0f}"


def _bar_panel(ax, names, means, stds, colors, title, percent=False):
    scale = 100 if percent else 1
    vals = [m * scale for m in means]
    errs = [s * scale for s in stds]
    bars = ax.bar(range(len(names)), vals, yerr=errs, color=colors, width=0.62,
                  error_kw={"ecolor": "#888888", "elinewidth": 1, "capsize": 3})
    ax.set_xticks(range(len(names)), names, rotation=20, ha="right")
    ax.set_title(title, fontsize=11, loc="left")
    top = max(v + e for v, e in zip(vals, errs)) or 1
    for b, v in zip(bars, vals):
        label = f"{v:.1f}%" if percent else (f"{v:.2f}" if v < 10 else f"{v:.0f}")
        ax.text(b.get_x() + b.get_width() / 2, v + top * 0.03, label, ha="center", va="bottom", fontsize=8, color=TEXT)
    ax.set_ylim(0, top * 1.18)
    _style(ax)


# ======================================================================= v1
def write_v1_report(results: dict, team: list[Engineer], out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v1_results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")

    comp = results["strategy_comparison"]
    names = list(comp)
    colors = [STRATEGY_COLORS.get(n, "#888888") for n in names]

    # Figure 1: four key metrics
    fig, axes = plt.subplots(2, 2, figsize=(10, 7.2))
    panels = [
        ("wait_p90", "P90 wait until work starts (min)", False),
        ("sla_breach_rate", "SLA breach rate", True),
        ("resolution_mean", "Mean resolution time (min)", False),
        ("reassign_rate", "Reassignment rate", True),
    ]
    for ax, (m, title, pct) in zip(axes.flat, panels):
        _bar_panel(ax, names, [comp[n][m]["mean"] for n in names], [comp[n][m]["std"] for n in names], colors, title, pct)
    fig.suptitle(f"Strategy comparison ({results['config']['tickets_per_day']} tickets/day, "
                 f"{len(results['config']['seeds'])} seeds, mean ± sd; lower is better)", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig.savefig(fig_dir / "v1_strategy_metrics.png", dpi=150)
    plt.close(fig)

    # Figure 2: workload per engineer
    wl = results["workload_by_engineer"]
    show = [n for n in ["weighted", "skill_only", "round_robin"] if n in wl]
    fig, ax = plt.subplots(figsize=(10, 4.2))
    width = 0.8 / len(show)
    ids = [e.id for e in team]
    for i, n in enumerate(show):
        xs = [j + (i - (len(show) - 1) / 2) * width for j in range(len(ids))]
        ax.bar(xs, [wl[n][e] / 60 for e in ids], width=width * 0.92, color=STRATEGY_COLORS[n], label=n)
    ax.set_xticks(range(len(ids)), [f"{e.id}\n{e.name.split()[0]}" for e in team], fontsize=8)
    ax.set_ylabel("Busy hours over the run", color=MUTED, fontsize=9)
    ax.set_title("Who does the work? Busy hours per engineer", fontsize=11, loc="left")
    ax.legend(frameon=False, fontsize=9, ncols=len(show))
    _style(ax)
    fig.tight_layout()
    fig.savefig(fig_dir / "v1_workload.png", dpi=150)
    plt.close(fig)

    # Figure 3: load sweep
    sweep = results["load_sweep"]
    levels = sweep["levels"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4))
    for ax, (m, title, pct) in zip(axes, [("wait_p90", "P90 wait (min) vs load", False), ("sla_breach_rate", "SLA breach rate vs load", True)]):
        for n in names:
            ys = [sweep["results"][n][str(l)][m]["mean"] * (100 if pct else 1) for l in levels]
            ax.plot(levels, ys, marker="o", markersize=6, linewidth=2, color=STRATEGY_COLORS.get(n), label=n)
        ax.set_xticks(levels)
        ax.set_xlabel("Tickets per day", color=MUTED, fontsize=9)
        ax.set_title(title + (" (%)" if pct else ""), fontsize=11, loc="left")
        _style(ax)
    axes[0].legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(fig_dir / "v1_load_sweep.png", dpi=150)
    plt.close(fig)

    # Figure 4: weight sensitivity
    sens = results["weight_sensitivity"]
    vnames = list(sens)
    vcolors = SERIES[: len(vnames)]
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.8))
    for ax, (m, title) in zip(axes, [("wait_p90", "P90 wait (min)"), ("avg_final_skill", "Avg skill of resolver"), ("workload_gini", "Workload Gini (0 = equal)")]):
        _bar_panel(ax, vnames, [sens[v]["metrics"][m]["mean"] for v in vnames], [sens[v]["metrics"][m]["std"] for v in vnames], vcolors, title)
    fig.suptitle("Weight sensitivity of the weighted strategy", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig.savefig(fig_dir / "v1_sensitivity.png", dpi=150)
    plt.close(fig)

    md = _v1_markdown(results, team)
    path = out_dir / "v1_strategy_comparison.md"
    path.write_text(md, encoding="utf-8")
    return path


def _pct_change(new: float, old: float) -> str:
    if old == 0:
        return "n/a"
    return f"{(new - old) / old * 100:+.0f}%"


def _v1_markdown(results: dict, team: list[Engineer]) -> str:
    comp = results["strategy_comparison"]
    cfg = results["config"]
    names = list(comp)
    w = comp["weighted"]
    baselines = [n for n in names if n != "weighted"]

    def m(n, k):
        return comp[n][k]["mean"]

    best_wait_base = min(baselines, key=lambda n: m(n, "wait_p90"))
    best_res_base = min(baselines, key=lambda n: m(n, "resolution_mean"))
    wl = results["workload_by_engineer"]
    busiest = {}
    for n in ["skill_only", "weighted", "round_robin"]:
        if n in wl:
            vals = wl[n]
            top = max(vals, key=vals.get)
            busiest[n] = (top, vals[top] / (sum(vals.values()) / len(vals)))
    eng_name = {e.id: e.name for e in team}

    lines = [
        "# v1 strategy comparison",
        "",
        f"> Generated by `python -m ticket_router simulate` ({dt.date.today().isoformat()}). All data is synthetic.",
        "> Assumptions and limits are in [`docs/simulation.md`](../docs/simulation.md). Use these numbers to **compare strategies**, "
        "not to predict any real team.",
        "",
        "## Setup",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Simulated period | {cfg['days']} working days (480 minutes each) |",
        f"| Volume | {cfg['tickets_per_day']} tickets per day on average (Poisson arrivals) |",
        f"| Team | {len(team)} synthetic engineers (`data/team.yaml`) |",
        f"| Repetitions | {len(cfg['seeds'])} random seeds; tables show mean ± sd |",
        "| Fair comparison | Under the same seed, every strategy sees **exactly the same** tickets and random events |",
        "",
        "## Summary",
        "",
        f"- **Waiting time**: weighted scoring has a P90 wait of {fmt('wait_p90', m('weighted', 'wait_p90'))} minutes; "
        f"the best baseline, `{best_wait_base}`, has {fmt('wait_p90', m(best_wait_base, 'wait_p90'))} minutes "
        f"({_pct_change(m('weighted', 'wait_p90'), m(best_wait_base, 'wait_p90'))}).",
        f"- **Resolution time**: weighted scoring averages {fmt('resolution_mean', m('weighted', 'resolution_mean'))} minutes; "
        f"the best baseline, `{best_res_base}`, averages {fmt('resolution_mean', m(best_res_base, 'resolution_mean'))} minutes "
        f"({_pct_change(m('weighted', 'resolution_mean'), m(best_res_base, 'resolution_mean'))}).",
        f"- **Right person first time**: weighted scoring reassigns {fmt('reassign_rate', m('weighted', 'reassign_rate'))} of tickets; "
        f"round robin reassigns {fmt('reassign_rate', m('round_robin', 'reassign_rate'))}.",
        f"- **Wrong assignments waste hours**: for the same tickets, `round_robin` used {fmt('total_busy_hours', m('round_robin', 'total_busy_hours'))} "
        f"team hours and weighted scoring used {fmt('total_busy_hours', m('weighted', 'total_busy_hours'))} "
        f"({(1 - m('weighted', 'total_busy_hours') / m('round_robin', 'total_busy_hours')) * 100:.0f}% fewer). "
        "People outside their skill area work slowly and often hand the ticket on halfway through.",
    ]
    if "skill_only" in busiest:
        top, ratio = busiest["skill_only"]
        lines.append(
            f"- **The cost of skill alone**: `skill_only` also rarely reassigns, but its busiest engineer, {eng_name[top]}, carries "
            f"{ratio:.1f}x the team average and the P90 wait reaches {fmt('wait_p90', m('skill_only', 'wait_p90'))} minutes. "
            "The top experts are overloaded and everything else queues behind them."
        )
    lines.append(
        f"- **The fairness trade-off**: weighted scoring has a workload Gini of {fmt('workload_gini', m('weighted', 'workload_gini'))}, "
        f"higher than round robin ({fmt('workload_gini', m('round_robin', 'workload_gini'))}). Round robin is \"even\" because everyone "
        "gets tickets they are bad at and everyone slows down; weighted scoring lets experts do more, with the fairness and waiting "
        "terms capping how much more."
    )
    lines += [
        "",
        "## 1. Five strategies",
        "",
        "![strategy metrics](figures/v1_strategy_metrics.png)",
        "",
    ]
    keys = ["wait_p90", "sla_breach_rate", "sla_breach_rate_sev_a", "resolution_mean", "reassign_rate", "avg_final_skill", "total_busy_hours", "workload_gini", "workload_max_over_mean"]
    lines.append("| Strategy | " + " | ".join(METRIC_LABELS[k] for k in keys) + " |")
    lines.append("|---" * (len(keys) + 1) + "|")
    for n in names:
        lines.append(f"| `{n}` | " + " | ".join(fmt(k, comp[n][k]["mean"], comp[n][k]["std"]) for k in keys) + " |")
    lines += [
        "",
        "Lower is better for waiting time, breach rates, resolution time, reassignment rate and the Gini coefficient; "
        "higher is better for average skill.",
        "",
        "## 2. Who ends up doing the work",
        "",
        "![workload](figures/v1_workload.png)",
        "",
        _workload_paragraph(results, team),
        "",
        "## 3. Stress test: more tickets per day",
        "",
        "![load sweep](figures/v1_load_sweep.png)",
        "",
    ]
    sweep = results["load_sweep"]
    levels = sweep["levels"]
    lines.append("| Strategy | " + " | ".join(f"P90 wait at {l}/day" for l in levels) + " | " + " | ".join(f"Breach rate at {l}/day" for l in levels) + " |")
    lines.append("|---" * (2 * len(levels) + 1) + "|")
    for n in names:
        r = sweep["results"][n]
        lines.append(
            f"| `{n}` | "
            + " | ".join(fmt("wait_p90", r[str(l)]["wait_p90"]["mean"]) for l in levels)
            + " | "
            + " | ".join(fmt("sla_breach_rate", r[str(l)]["sla_breach_rate"]["mean"]) for l in levels)
            + " |"
        )
    lines += [
        "",
        "The busier the team, the wider the gap: a wrong assignment burns extra hours (work started, then handed on), "
        "and that waste hurts most when capacity is tight.",
        "",
        "## 4. Weight sensitivity",
        "",
        "![sensitivity](figures/v1_sensitivity.png)",
        "",
    ]
    sens = results["weight_sensitivity"]
    sk = ["wait_p90", "resolution_mean", "reassign_rate", "avg_final_skill", "workload_gini", "workload_max_over_mean"]
    lines.append("| Weight set | skill / wait / fairness / continuity / speed | " + " | ".join(METRIC_LABELS[k] for k in sk) + " |")
    lines.append("|---" * (len(sk) + 2) + "|")
    for v, d in sens.items():
        ww = d["weights"]
        wstr = " / ".join(f"{ww[k]:.2f}" for k in ["skill", "wait", "fairness", "continuity", "speed"])
        lines.append(f"| `{v}` | {wstr} | " + " | ".join(fmt(k, d["metrics"][k]["mean"], d["metrics"][k]["std"]) for k in sk) + " |")
    lines += [
        "",
        _sensitivity_paragraph(sens),
        "",
        "## 5. What this report cannot tell you",
        "",
        "- The team, tickets and handling times all come from the simulator's assumptions (see `docs/simulation.md`); "
        "absolute numbers are not forecasts.",
        "- The v1 simulator assumes the skill matrix is accurate. Self-reported skills are often wrong in practice; "
        "v3 models that and learns from outcomes.",
        "- Before a real launch, replay real historical tickets, then run in shadow mode (recommend only, no automatic assignment).",
        "",
        f"_Runtime: {results.get('runtime_seconds', '?')} s._",
        "",
    ]
    return "\n".join(lines)


def _workload_paragraph(results: dict, team: list[Engineer]) -> str:
    wl = results["workload_by_engineer"]
    names = {e.id: e.name for e in team}
    out = ["Busy hours per engineer under three strategies. "]
    if "skill_only" in wl:
        v = wl["skill_only"]
        mean = sum(v.values()) / len(v)
        top3 = sorted(v, key=v.get, reverse=True)[:3]
        desc = ", ".join(f"{names[i]} ({v[i] / mean:.1f}x average)" for i in top3)
        out.append(f"Under `skill_only` the three busiest people are {desc}. It always picks the most skilled person who speaks "
                   "the language, so they take almost every ticket in their area. ")
    if "round_robin" in wl:
        out.append("Under `round_robin` everyone is equally busy, but at the price of many tickets going to the wrong people, "
                   "so total team hours are much higher (see the table above). ")
    if "weighted" in wl:
        v = wl["weighted"]
        mean = sum(v.values()) / len(v)
        top = max(v, key=v.get)
        out.append(f"Under weighted scoring the busiest is {names[top]} ({v[top] / mean:.1f}x average): experts do more, "
                   "but the waiting and fairness terms cap it.")
    return "".join(out)


def _sensitivity_paragraph(sens: dict) -> str:
    def mean(v, k):
        return sens[v]["metrics"][k]["mean"]

    vs = list(sens)
    fastest = min(vs, key=lambda v: mean(v, "wait_p90"))
    most_skilled = max(vs, key=lambda v: mean(v, "avg_final_skill"))
    most_equal = min(vs, key=lambda v: mean(v, "workload_gini"))
    least_equal = max(vs, key=lambda v: mean(v, "workload_gini"))
    parts = [
        "Each row changes only the weights; tickets and team are identical. ",
        f"Shortest wait: `{fastest}` ({mean(fastest, 'wait_p90'):.0f} min). "
        f"Highest skill of the final handler: `{most_skilled}` ({mean(most_skilled, 'avg_final_skill'):.2f}). "
        f"Most even workload: `{most_equal}` (Gini {mean(most_equal, 'workload_gini'):.2f}); "
        f"least even: `{least_equal}` (Gini {mean(least_equal, 'workload_gini'):.2f}). ",
    ]
    if "speed_heavy" in sens:
        parts.append(
            f"`speed_heavy` (favouring whoever is fastest) has a Gini of {mean('speed_heavy', 'workload_gini'):.2f} and its busiest "
            f"person carries {mean('speed_heavy', 'workload_max_over_mean'):.2f}x the average: it pushes work onto fast people, "
            "which is the incentive problem described in `docs/design-decisions.md`. "
        )
    parts.append(
        "The simulator does not model service quality or customer satisfaction; average skill is only a proxy. "
        "Even if a weight set wins on waiting time, switching to it is a business trade-off to agree with the TA and the manager."
    )
    return "".join(parts)


# ======================================================================= v2
CLASSIFIER_COLORS = {"llm": "#257de0", "keyword": "#f47230", "tfidf_logreg": "#00b894"}
CATEGORY_SHORT = {
    "identity_access": "identity", "email_delivery": "email", "network_connectivity": "network",
    "file_sync_storage": "files", "billing_license": "billing", "performance_crash": "perf/crash",
    "data_database": "data/db", "api_integration": "api",
}


def _clf_label(name: str) -> str:
    if name.startswith("llm"):
        return "LLM (structured output)"
    return {"keyword": "Keyword rules", "tfidf_logreg": "TF-IDF + logistic regression"}.get(name, name)


def write_agent_eval_figure(data: dict, path: Path) -> Path:
    """Engine only vs engine + agent on the ambiguous scenario set."""
    r = data["results"]
    n = len(r)
    engine = [sum(x["engine_ok"] for x in r), sum(x["classifier_category"] == x["true_category"] for x in r)]
    agent = [sum(x["agent_ok"] for x in r), sum(x["agent_category_ok"] for x in r)]
    groups = ["Picked an acceptable engineer", "Identified the true category"]
    base = {"tfidf": "TF-IDF", "llm": "LLM", "keyword": "keyword rules"}.get(data.get("base", ""), data.get("base", ""))
    fig, ax = plt.subplots(figsize=(8, 3.6))
    w = 0.36
    for k, (vals, label, color) in enumerate([(engine, f"Engine only ({base} classifier)", "#8a8a8a"), (agent, "Engine + agent", "#257de0")]):
        xs = [j + (k - 0.5) * w for j in range(len(groups))]
        bars = ax.bar(xs, [v / n * 100 for v in vals], width=w * 0.92, color=color, label=label)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v / n * 100 + 2, f"{v}/{n}", ha="center", fontsize=9, color=TEXT)
    ax.set_xticks(range(len(groups)), groups)
    ax.set_ylim(0, 112)
    ax.set_ylabel("Share of tickets (%)", color=MUTED, fontsize=9)
    ax.set_title(f"Exception agent on {n} ambiguous held-out tickets", fontsize=11, loc="left", pad=28)
    ax.legend(frameon=False, fontsize=9, ncols=2, loc="lower left", bbox_to_anchor=(0, 1.0), borderaxespad=0.2)
    wrong = [x for x in r if x["classifier_category"] != x["true_category"]]
    rescued = sum((not x["engine_ok"]) and x["agent_ok"] for x in r)
    broke = sum(x["engine_ok"] and not x["agent_ok"] for x in r)
    fig.text(0.01, 0.01, f"Classifier mistakes corrected: {sum(x['agent_category_ok'] for x in wrong)}/{len(wrong)}  ·  "
             f"wrong assignments rescued: {rescued}  ·  correct assignments broken: {broke}", fontsize=9, color=MUTED)
    _style(ax)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return Path(path)


def _clf_color(name: str) -> str:
    return CLASSIFIER_COLORS["llm"] if name.startswith("llm") else CLASSIFIER_COLORS.get(name, "#6a4ce2")


def _confusion_figure(res: dict, path: Path) -> None:
    from .taxonomy import CATEGORY_CODES

    cols = CATEGORY_CODES + ["none"]
    mat = [[res["confusion"][t].get(p, 0) for p in cols] for t in CATEGORY_CODES]
    fig, ax = plt.subplots(figsize=(7.2, 5.6))
    ax.imshow(mat, cmap="Blues", vmin=0, vmax=max(max(r) for r in mat))
    for i, row in enumerate(mat):
        for j, v in enumerate(row):
            if v:
                ax.text(j, i, str(v), ha="center", va="center", fontsize=9, color="white" if v > 6 else TEXT)
    ax.set_xticks(range(len(cols)), [CATEGORY_SHORT.get(c, "abstain") for c in cols], rotation=35, ha="right", fontsize=8)
    ax.set_yticks(range(len(CATEGORY_CODES)), [CATEGORY_SHORT[c] for c in CATEGORY_CODES], fontsize=8)
    ax.set_xlabel("Predicted", color=MUTED, fontsize=9)
    ax.set_ylabel("True", color=MUTED, fontsize=9)
    ax.set_title(f"Confusion matrix: {res['name']} (accuracy {res['accuracy']:.0%})", fontsize=11, loc="left", color=TEXT)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def _safe(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)


def write_v2_eval_report(results: dict, out_dir: Path) -> Path:
    from .evaluation import write_predictions_csv
    from .taxonomy import CATEGORIES, CATEGORY_CODES

    out_dir = Path(out_dir)
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    slim = {**results, "classifiers": {k: {kk: vv for kk, vv in v.items()} for k, v in results["classifiers"].items()}}
    (out_dir / "v2_eval_results.json").write_text(json.dumps(slim, indent=2, ensure_ascii=False), encoding="utf-8")
    write_predictions_csv(results, out_dir / "v2_predictions.csv")

    clfs = results["classifiers"]
    names = list(clfs)
    # accuracy by subset; the held-out set is the best guide to production
    hold = results.get("holdout", {})
    subsets = [("Easy", lambda n: clfs[n]["accuracy_easy"] or 0),
               ("Misleading keywords", lambda n: clfs[n]["accuracy_by_trap"].get("misleading_keywords", 0)),
               ("No keywords", lambda n: clfs[n]["accuracy_by_trap"].get("no_keywords", 0))]
    if hold:
        subsets.append((f"Held-out set ({next(iter(hold.values()))['n']} hard tickets)", lambda n: hold[n]["accuracy"] if n in hold else 0))
    fig, ax = plt.subplots(figsize=(9, 4))
    width = 0.8 / len(names)
    for i, n in enumerate(names):
        xs = [j + (i - (len(names) - 1) / 2) * width for j in range(len(subsets))]
        vals = [f(n) * 100 for _, f in subsets]
        bars = ax.bar(xs, vals, width=width * 0.92, color=_clf_color(n), label=_clf_label(n))
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}", ha="center", fontsize=8, color=TEXT)
    ax.set_xticks(range(len(subsets)), [s for s, _ in subsets])
    ax.set_ylim(0, 112)
    ax.set_ylabel("Accuracy (%)", color=MUTED, fontsize=9)
    ax.set_title(f"Ticket classification accuracy ({results['n']} hand-written tickets + held-out set)", fontsize=11, loc="left", pad=28)
    ax.legend(frameon=False, fontsize=9, ncols=len(names), loc="lower left", bbox_to_anchor=(0, 1.0), borderaxespad=0.2)
    _style(ax)
    fig.tight_layout()
    fig.savefig(fig_dir / "v2_accuracy.png", dpi=150)
    plt.close(fig)
    for n in names:
        _confusion_figure(clfs[n], fig_dir / f"v2_confusion_{_safe(n)}.png")

    # ---------------------------------------------------------- markdown
    rows = clfs[names[0]]["predictions"]
    n_hard = sum(r["difficulty"] == "hard" for r in rows)
    n_mk = sum(r["trap"] == "misleading_keywords" for r in rows)
    n_nk = sum(r["trap"] == "no_keywords" for r in rows)
    has_llm = any(n.startswith("llm") for n in names)
    L = [
        "# v2 ticket understanding: classifier evaluation",
        "",
        f"> Generated by `python -m ticket_router eval` ({dt.date.today().isoformat()}). "
        "Method: [`docs/ticket-understanding.md`](../docs/ticket-understanding.md).",
        "",
        "## Evaluation set",
        "",
        f"- `{results['eval_set']}`: {results['n']} **hand-written** tickets, 12 per category across 8 categories, half English and half Chinese.",
        f"- {results['n'] - n_hard} are easy and {n_hard} are hard: {n_mk} contain **misleading keywords** (words from another category, "
        f"while the root cause is not that category) and {n_nk} contain **no keywords** (the problem is described in everyday language).",
        "- The set is only used for testing, never for training or tuning rules.",
        "",
        "## Results",
        "",
        "![accuracy](figures/v2_accuracy.png)",
        "",
        "| Method | Accuracy | Macro-F1 | Easy | Hard | Misleading keywords | No keywords | English | Chinese | Abstain rate | Mean latency | Tokens (in / out) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for n in names:
        r = clfs[n]
        lat = f"{r['latency_ms_mean']:.1f} ms" if r["latency_ms_mean"] is not None else "(all from cache)"
        tok = f"{r['input_tokens_total']:,} / {r['output_tokens_total']:,}" if r["input_tokens_total"] else "0"
        L.append(
            f"| `{n}` | {r['accuracy']:.1%} | {r['macro_f1']:.3f} | {(r['accuracy_easy'] or 0):.1%} | {r['accuracy_hard']:.1%} | "
            f"{r['accuracy_by_trap'].get('misleading_keywords', 0):.1%} | {r['accuracy_by_trap'].get('no_keywords', 0):.1%} | "
            f"{r['accuracy_by_language']['en']:.1%} | {r['accuracy_by_language']['zh']:.1%} | {r['abstain_rate']:.1%} | {lat} | {tok} |"
        )
    if not has_llm:
        L += [
            "",
            "> **The LLM row has not been run.** Add an API key to `.env` and run `python -m ticket_router eval --with-llm`; "
            "this report then includes the LLM results.",
        ]
    L += ["", "## Key findings", ""]
    kw, ml = clfs.get("keyword"), clfs.get("tfidf_logreg")
    if kw:
        L.append(
            f"- **Keyword rules** score {kw['accuracy_easy']:.0%} on easy tickets but only {kw['accuracy_hard']:.0%} on hard ones, "
            f"and {kw['abstain_rate']:.0%} of tickets match no keyword at all (abstain, so the TA must triage them). "
            "Rules read the surface, not the meaning."
        )
    if ml:
        L.append(
            f"- **TF-IDF + logistic regression** scores {results['tfidf_in_distribution_accuracy']:.0%} on template tickets that look like "
            f"its training data, but {ml['accuracy']:.0%} on hand-written tickets ({ml['accuracy_hard']:.0%} on hard ones). "
            "That is the cost of **distribution shift**: a good offline score does not mean it works in production."
        )
    for n in names:
        if n.startswith("llm"):
            r = clfs[n]
            line = f"- **LLM (`{n}`)**: {r['accuracy']:.0%} overall, {r['accuracy_hard']:.0%} on hard tickets."
            if r["input_tokens_total"]:
                per = (r["input_tokens_total"] + r["output_tokens_total"]) / r["n"]
                line += f" About {per:.0f} tokens per ticket."
            if r["error_count"]:
                line += f" {r['error_count']} calls failed (first error: {r['first_error']})."
            L.append(line)
    hold = results.get("holdout", {})
    if hold:
        L += [
            "",
            "## Held-out set (harder, never used to tune prompts or rules)",
            "",
            f"`{results.get('holdout_set', '')}`: {next(iter(hold.values()))['n']} tickets that look more like real email "
            "(forwards, signatures, typos, mixed Chinese and English, two issues in one ticket, no technical words at all). "
            "These scores are the better guide to production performance.",
            "",
            "| Method | Accuracy | Macro-F1 | Noisy | Two issues | Misleading keywords | No keywords | Abstain rate |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for n, r in hold.items():
            bt = r["accuracy_by_trap"]
            L.append(
                f"| `{n}` | {r['accuracy']:.1%} | {r['macro_f1']:.3f} | {bt.get('realistic_noise', 0):.1%} | {bt.get('multi_issue', 0):.1%} | "
                f"{bt.get('misleading_keywords', 0):.1%} | {bt.get('no_keywords', 0):.1%} | {r['abstain_rate']:.1%} |"
            )
        L += ["", "Held-out tickets each method got wrong:", ""]
        for n, r in hold.items():
            wrong = [p for p in r["predictions"] if p["pred"] != p["true"]]
            L.append(f"- `{n}`: {len(wrong)} wrong" + (": " + "; ".join(
                f"{p['id']} {p['title']} (true {p['true']}, predicted {p['pred'] or 'abstain'})" for p in wrong[:8]) if wrong else ""))
    L += [
        "",
        "## F1 by category",
        "",
        "| Category | " + " | ".join(f"`{n}`" for n in names) + " |",
        "|---" * (len(names) + 1) + "|",
    ]
    for c in CATEGORY_CODES:
        L.append(f"| {CATEGORIES[c].name_en} | " + " | ".join(f"{clfs[n]['per_category_f1'][c]:.2f}" for n in names) + " |")
    L += ["", "## Confusion matrices", "", "Rows are true categories, columns are predictions; the diagonal is correct. "
          "The `abstain` column counts tickets the method declined to classify.", ""]
    for n in names:
        L.append(f"![confusion {n}](figures/v2_confusion_{_safe(n)}.png)")
        L.append("")
    L += ["## Error analysis (tickets each method got wrong)", "",
          "Error analysis is more useful than the headline score: it tells you whether to fix rules, add data or change the prompt.", ""]
    for n in names:
        wrong = [p for p in clfs[n]["predictions"] if p["pred"] != p["true"]]
        L.append(f"### `{n}`: {len(wrong)} wrong")
        L.append("")
        if wrong:
            L.append("| ID | Difficulty / trap | Title | True category | Predicted |")
            L.append("|---|---|---|---|---|")
            for p in wrong[:20]:
                L.append(f"| {p['id']} | {p['difficulty']} / {p['trap'] or '-'} | {p['title']} | {p['true']} | {p['pred'] or '(abstain)'} |")
            if len(wrong) > 20:
                L.append(f"| … | | {len(wrong) - 20} more in `v2_predictions.csv` | | |")
        L.append("")
    L += [
        "## Limits of this evaluation",
        "",
        "- 96 tickets is a small set: 12 per category, so one ticket moves accuracy by about one point. Do not over-read small gaps.",
        "- The evaluation set, the held-out set, the keyword lists and the prompt share one author, which can share blind spots. "
        "Better: two people label independently, measure agreement, then discuss the disagreements.",
        "- Real tickets are longer and messier (signatures, forwarding chains, screenshots). Re-evaluate on real historical tickets before launch.",
        "",
        "Per-ticket predictions are in `v2_predictions.csv`.",
        "",
    ]
    path = out_dir / "v2_classifier_eval.md"
    path.write_text("\n".join(L), encoding="utf-8")
    return path


def _scenario_short(label: str) -> str:
    if label.startswith("oracle"):
        return "oracle"
    if label.startswith("manual"):
        return "manual TA"
    if label.startswith("llm"):
        return "llm"
    return label


def write_v2_impact_report(impact: dict, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v2_impact_results.json").write_text(json.dumps(impact, indent=2, ensure_ascii=False), encoding="utf-8")
    sc = impact["scenarios"]
    labels = list(sc)
    short = [_scenario_short(l) for l in labels]
    color_map = {"oracle": "#6a4ce2", "manual TA": "#888888"}
    colors = [color_map.get(s) or _clf_color(s) for s in short]
    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    for ax, (m, title, pct) in zip(axes, [("reassign_rate", "Reassignment rate", True), ("wait_p90", "P90 wait (min)", False), ("resolution_mean", "Mean resolution (min)", False)]):
        _bar_panel(ax, short, [sc[l][m]["mean"] for l in labels], [sc[l][m]["std"] for l in labels], colors, title, pct)
    fig.suptitle("Business impact: weighted routing fed by each classifier", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig.savefig(fig_dir / "v2_impact.png", dpi=150)
    plt.close(fig)

    keys = ["reassign_rate", "wait_p90", "sla_breach_rate", "resolution_mean", "total_busy_hours"]
    stats = impact.get("classifier_stats", {})
    ta_min = impact["ta_triage_minutes"]
    L = [
        "# v2 business impact: what classification accuracy is worth",
        "",
        f"> Generated by `python -m ticket_router impact` ({dt.date.today().isoformat()}).",
        f"> Setup: weighted routing, {impact['tickets_per_day']} tickets per day, {len(impact['seeds'])} random seeds; "
        f"when a classifier abstains, the TA triages the ticket by hand, taking {ta_min:.0f} minutes.",
        "",
        "Method: each classifier's **confusion matrix** (evaluation and held-out sets combined) is replayed in the simulator. "
        "When a ticket whose true category is X arrives, the category the router \"sees\" is drawn from row X of the matrix. "
        "A wrong category sends the ticket to an expert in the wrong area, who hands it on halfway through; "
        "an abstention makes the ticket wait for the TA first.",
        "",
        "![impact](figures/v2_impact.png)",
        "",
        "| Scenario | Wrong category (eval) | Abstained (eval) | " + " | ".join(METRIC_LABELS[k] for k in keys) + " | TA triage hours |",
        "|---" * (len(keys) + 4) + "|",
    ]
    for l in labels:
        st = stats.get(l)
        if l.startswith("oracle"):
            wrong, abst = "0%", "0%"
        elif l.startswith("manual"):
            wrong, abst = "0%", "100% (all manual)"
        elif st:
            wrong, abst = f"{st['wrong_rate']:.1%}", f"{st['abstain_rate']:.1%}"
        else:
            wrong, abst = "?", "?"
        ta_hours = sc[l]["ta_triage_rate"]["mean"] * sc[l]["tickets"]["mean"] * ta_min / 60
        L.append(f"| {l} | {wrong} | {abst} | " + " | ".join(fmt(k, sc[l][k]["mean"], sc[l][k]["std"]) for k in keys) + f" | {ta_hours:.0f} |")
    o = next((l for l in labels if l.startswith("oracle")), None)
    manual = next((l for l in labels if l.startswith("manual")), None)
    L += ["", "## How to read it", ""]
    if o:
        L.append(f"- `oracle` is the ceiling: categories are always right. Reassignment rate {fmt('reassign_rate', sc[o]['reassign_rate']['mean'])}, "
                 f"P90 wait {fmt('wait_p90', sc[o]['wait_p90']['mean'])} minutes.")
    for l in labels:
        if l in (o, manual):
            continue
        st = stats.get(l, {})
        L.append(
            f"- `{l}`: {st.get('wrong_rate', float('nan')):.0%} wrong and {st.get('abstain_rate', float('nan')):.0%} abstained on the evaluation sets; "
            f"in the simulation, reassignment rate {fmt('reassign_rate', sc[l]['reassign_rate']['mean'])} and "
            f"P90 wait {fmt('wait_p90', sc[l]['wait_p90']['mean'])} minutes."
        )
    if manual:
        L.append(
            f"- `manual TA triage`: every ticket waits for the TA first. Categories are always right, but the P90 wait rises to "
            f"{fmt('wait_p90', sc[manual]['wait_p90']['mean'])} minutes and the TA spends about "
            f"{sc[manual]['ta_triage_rate']['mean'] * sc[manual]['tickets']['mean'] * ta_min / 60:.0f} hours triaging. "
            "That is why the routing was automated in the first place."
        )
    L += [
        "",
        "## Three takeaways",
        "",
        "1. **Reassignments come from wrong categories, not from abstentions.** An abstention only makes the ticket wait for the TA; "
        "a wrong category sends it to the wrong expert, who hands it on halfway through. Not every wrong category causes a reassignment: "
        "if the person it lands on also knows the true area (skill ≥ 0.4), they solve it. So compare classifiers on both columns, "
        "and do not over-read gaps smaller than one standard deviation.",
        "2. **Abstaining is cheaper than guessing wrong.** A classifier that says \"not sure\" when it is not sure is good design; "
        "v3 uses the classifier's confidence to decide when to involve a person or the agent.",
        "3. **The simulated TA has unlimited triage capacity** (only a fixed delay). A real TA also queues, so the true cost of manual triage is higher than shown.",
        "",
    ]
    path = out_dir / "v2_business_impact.md"
    path.write_text("\n".join(L), encoding="utf-8")
    return path


# ======================================================================= v3
V3_COLORS = {"weighted (v1)": "#888888", "expected_cost": "#257de0", "expected_cost + learning": "#00b894", "batch_pull + learning": "#6a4ce2"}
V3_SHORT = {"weighted (v1)": "weighted\n(v1)", "expected_cost": "expected\ncost", "expected_cost + learning": "expected cost\n+ learning", "batch_pull + learning": "batch pull\n+ learning"}
COMPONENT_LABELS = {
    "wait": "Customer waiting cost", "breach": "SLA breach risk", "rework": "Hand-off risk", "overnight": "Overnight carry-over",
    "reserve": "Reserve capacity for Sev A", "fairness": "Workload fairness", "context": "Context switching", "fatigue": "Fatigue (recent Sev A)",
    "escalation_risk": "Upset or repeat customer", "growth": "Growth (stretch tickets)", "tier": "Customer tier", "complexity": "Complexity",
}


def write_v3_report(results: dict, out_dir: Path) -> Path:
    out_dir = Path(out_dir)
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "v3_results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    real = results["realistic"]
    labels = list(real)
    colors = [V3_COLORS.get(l, "#888888") for l in labels]
    short = [V3_SHORT.get(l, l) for l in labels]

    fig, axes = plt.subplots(2, 2, figsize=(10, 7.4))
    for ax, (m, title, pct) in zip(axes.flat, [
        ("outcome_cost_per_ticket", "Outcome cost per ticket (working min)", False),
        ("wait_p90", "P90 wait until work starts (min)", False),
        ("weighted_breach_rate", "SLA breach rate (tier-weighted)", True),
        ("sla_breach_rate_sev_a", "Sev A SLA breach rate", True),
    ]):
        _bar_panel(ax, short, [real[l][m]["mean"] for l in labels], [real[l][m]["std"] for l in labels], colors, title, pct)
        ax.tick_params(axis="x", rotation=0)
    fig.suptitle("v3 strategies in the realistic world (mean ± sd over seeds; lower is better)", fontsize=12, color=TEXT)
    fig.tight_layout()
    fig.savefig(fig_dir / "v3_strategies.png", dpi=150)
    plt.close(fig)

    abl = results["ablation"]
    full = abl["full"]
    comps = [c for c in abl if c != "full"]
    import numpy as _np

    deltas, ci = {}, {}
    for c in comps:
        diff = _np.array(abl[c]["per_seed_outcome_cost"]) - _np.array(full["per_seed_outcome_cost"])  # same seeds -> paired
        deltas[c] = float(diff.mean())
        ci[c] = float(1.96 * diff.std(ddof=1) / _np.sqrt(len(diff))) if len(diff) > 1 else 0.0
    results["_ablation_ci"] = ci
    order = sorted(comps, key=lambda c: deltas[c])
    fig, ax = plt.subplots(figsize=(9, 5))
    vals = [deltas[c] for c in order]
    ax.barh(range(len(order)), vals, xerr=[ci[c] for c in order], color=["#257de0" if v > 0 else "#f47230" for v in vals], height=0.6,
            error_kw={"ecolor": "#888888", "elinewidth": 1, "capsize": 3})
    ax.set_yticks(range(len(order)), [c for c in order], fontsize=9)
    ax.axvline(0, color="#999999", linewidth=0.8)
    for i, (c, v) in enumerate(zip(order, vals)):  # label sits past the end of the error bar
        x = v + ci[c] + 0.6 if v >= 0 else v - ci[c] - 0.6
        ax.text(x, i, f"{v:+.1f}", va="center", ha="left" if v >= 0 else "right", fontsize=8, color=TEXT)
    lim = max(abs(v) + ci[c] for c, v in zip(order, vals)) + 6
    ax.set_xlim(-lim, lim)
    ax.set_xlabel("Change in outcome cost per ticket when this dimension is REMOVED (min, paired, 95% CI)\n> 0: the dimension helps   < 0: removing it would help", color=MUTED, fontsize=9)
    ax.set_title("Ablation: what each dimension is worth", fontsize=11, loc="left")
    _style(ax)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.yaxis.grid(False)
    fig.tight_layout()
    fig.savefig(fig_dir / "v3_ablation.png", dpi=150)
    plt.close(fig)

    lr = results["learning"]
    sds = list(lr)
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.8))
    for name, color in [("no learning", "#257de0"), ("learning", "#00b894")]:
        axes[0].plot([float(x) for x in sds], [lr[x][name]["outcome_cost_per_ticket"]["mean"] for x in sds], marker="o", linewidth=2, color=color, label=name)
    axes[0].set_title("Outcome cost per ticket", fontsize=11, loc="left")
    axes[1].plot([float(x) for x in sds], [lr[x]["learning"]["skill_error_declared"]["mean"] for x in sds], marker="o", linewidth=2, color="#888888", label="skill matrix only")
    axes[1].plot([float(x) for x in sds], [lr[x]["learning"]["skill_error_learned"]["mean"] for x in sds], marker="o", linewidth=2, color="#00b894", label="learned from outcomes")
    axes[1].set_title("Error in each person's hand-off risk", fontsize=11, loc="left")
    for ax in axes:
        ax.set_xlabel("How wrong the skill matrix is (sd)", color=MUTED, fontsize=9)
        ax.set_xticks([float(x) for x in sds])
        ax.legend(frameon=False, fontsize=8)
        _style(ax)
    fig.tight_layout()
    fig.savefig(fig_dir / "v3_learning.png", dpi=150)
    plt.close(fig)

    path = out_dir / "v3_advanced_routing.md"
    path.write_text(_v3_markdown(results, deltas), encoding="utf-8")
    return path


def _v3_markdown(results: dict, deltas: dict) -> str:
    real, simple, abl, lr = results["realistic"], results["simple_world"], results["ablation"], results["learning"]
    cfg = results["config"]
    w, ec, ecl, bp = "weighted (v1)", "expected_cost", "expected_cost + learning", "batch_pull + learning"

    def m(d, k):
        return d[k]["mean"]

    keys = ["outcome_cost_per_ticket", "wait_p90", "weighted_breach_rate", "sla_breach_rate_sev_a", "resolution_mean",
            "reassign_rate", "total_busy_hours", "workload_gini", "overnight_rate", "growth_tickets"]
    labels = {**METRIC_LABELS, "outcome_cost_per_ticket": "Outcome cost per ticket (min)", "weighted_breach_rate": "Breach rate (tier-weighted)",
              "overnight_rate": "Tickets carried overnight", "growth_tickets": "Stretch tickets"}

    def f(k, v, sd=None):
        if k == "growth_tickets":
            return f"{v:.0f}" if sd is None else f"{v:.0f} ± {sd:.0f}"
        if k == "overnight_rate":
            return fmt("reassign_rate", v, sd)
        if k == "weighted_breach_rate":
            return fmt("sla_breach_rate", v, sd)
        return fmt(k, v, sd)

    L = [
        "# v3 advanced routing: expected-cost engine, learning from outcomes, batch matching",
        "",
        f"> Generated by `python -m ticket_router v3` ({dt.date.today().isoformat()}). Reasoning: "
        "[`docs/design-decisions.md`](../docs/design-decisions.md); implementation: [`docs/routing-engine.md`](../docs/routing-engine.md).",
        "> All numbers come from a simulator with synthetic data and are only for comparing methods.",
        "",
        "## Setup: a more realistic simulated world",
        "",
        "The v1 world is idealised: the skill matrix is exact, every ticket has one issue, every customer is the same. "
        "v3 turns on the switches below (`realism` in `config/default.yaml`). v1 and v2 experiments are unaffected and their numbers do not change.",
        "",
        "| Real-world factor | Setting |",
        "|---|---|",
        f"| Skill matrix is wrong | true skill = matrix value ± about {cfg['realism'].get('skill_noise_sd', 0)} (the router never sees the truth) |",
        f"| Two issues in one ticket | {cfg['realism'].get('multi_issue_rate', 0):.0%} of tickets carry a second issue |",
        f"| Context switching | each open ticket in another area adds {cfg['realism'].get('context_switch_penalty', 0):.0%} to handling time |",
        "| Complexity hint | the router sees low / medium / high complexity, but 20% of hints are wrong |",
        f"| Upset or repeat customers | {cfg['realism'].get('escalation_risk_rate', 0):.0%} of tickets; more likely to demand a new engineer if handled by someone with skill below 0.6 |",
        f"| End-of-day interruption | work cut off by the end of a shift costs {cfg['realism'].get('overnight_resume_penalty', 0):.0%} of the remaining time extra the next morning |",
        "| Customer tiers | standard 70% / premium 25% / strategic 5%; breach cost ×1 / ×1.5 / ×2.5 |",
        "",
        f"{cfg['tickets_per_day']} tickets per day, {cfg['days']} working days, {len(cfg['seeds'])} random seeds (mean ± sd).",
        "",
        "**Outcome cost per ticket** is the new headline metric: the cost of what **actually happened** to each ticket "
        "(customer wait × 0.5 × tier + breach penalty × tier + engineer time actually spent), in working minutes. "
        "It uses the same prices as the expected-cost engine, so it naturally favours that engine. The raw metrics (wait, breaches) "
        "are listed next to it for that reason.",
        "",
        "## 1. Four strategies in the realistic world",
        "",
        "![v3 strategies](figures/v3_strategies.png)",
        "",
        "| Strategy | " + " | ".join(labels[k] for k in keys) + " |",
        "|---" * (len(keys) + 1) + "|",
    ]
    for label, d in real.items():
        L.append(f"| {label} | " + " | ".join(f(k, d[k]["mean"], d[k]["std"]) for k in keys) + " |")
    L += [
        "",
        "Highlights (generated from the data):",
        "",
        f"- **Expected cost vs v1 weighted scoring**: outcome cost {m(real[ec], 'outcome_cost_per_ticket'):.0f} vs {m(real[w], 'outcome_cost_per_ticket'):.0f} minutes per ticket; "
        f"P90 wait {m(real[ec], 'wait_p90'):.0f} vs {m(real[w], 'wait_p90'):.0f} minutes; tier-weighted breach rate {m(real[ec], 'weighted_breach_rate'):.1%} vs {m(real[w], 'weighted_breach_rate'):.1%}.",
        f"- **Learning from outcomes**: with learning, outcome cost is {m(real[ecl], 'outcome_cost_per_ticket'):.0f} minutes per ticket "
        f"(without: {m(real[ec], 'outcome_cost_per_ticket'):.0f}). Whether that gap matters depends on how wrong the skill matrix is; see section 4.",
        f"- **Batch matching (push + pull)**: tier-weighted breach rate {m(real[bp], 'weighted_breach_rate'):.1%}, P90 wait {m(real[bp], 'wait_p90'):.0f} minutes; "
        f"but the Sev A breach rate is {m(real[bp], 'sla_breach_rate_sev_a'):.1%} (push routing: {m(real[ecl], 'sla_breach_rate_sev_a'):.1%}). "
        "The shared queue fills freed capacity with the longest-waiting ordinary tickets, but it also keeps experts fully booked more often, "
        "so an urgent ticket is less likely to start at once.",
        f"- **Growth**: the expected-cost engine gives out {m(real[ecl], 'growth_tickets'):.0f} stretch tickets (v1: {m(real[w], 'growth_tickets'):.0f}, by accident), "
        "all low-risk Sev C tickets from standard customers.",
        "",
        "## 2. Does it get worse in the simple v1 world?",
        "",
        "A new method should not only win in the world it was designed for. The same strategies in the v1 world:",
        "",
        "| Strategy | Outcome cost per ticket | P90 wait | Breach rate | Reassignment rate |",
        "|---|---|---|---|---|",
    ]
    for label, d in simple.items():
        L.append(f"| {label} | {m(d, 'outcome_cost_per_ticket'):.0f} | {m(d, 'wait_p90'):.0f} | {m(d, 'sla_breach_rate'):.1%} | {m(d, 'reassign_rate'):.1%} |")
    L += [
        "",
        "## 3. Ablation: what each dimension is worth",
        "",
        "An ablation switches off one dimension at a time, keeps everything else fixed, and measures whether results get better or worse. "
        "It is the standard way to decide whether a dimension earns its place.",
        "",
        "![ablation](figures/v3_ablation.png)",
        "",
        "Under the same seed, the full engine and the engine with one dimension removed face exactly the same tickets, so the results can be "
        "subtracted seed by seed (a paired comparison) and given a 95% confidence interval. Only an interval that does not cross zero "
        "shows a real effect rather than noise.",
        "",
        "| Dimension removed | Change in outcome cost per ticket (95% CI) | Change in P90 wait | Change in tier-weighted breach rate | Change in Gini | Change in stretch tickets |",
        "|---|---|---|---|---|---|",
    ]
    full = abl["full"]
    for c in sorted(deltas, key=lambda c: -deltas[c]):
        d = abl[c]
        L.append(
            f"| {COMPONENT_LABELS.get(c, c)} (`{c}`) | {deltas[c]:+.1f} (±{results['_ablation_ci'][c]:.1f}) | {m(d, 'wait_p90') - m(full, 'wait_p90'):+.0f} | "
            f"{(m(d, 'weighted_breach_rate') - m(full, 'weighted_breach_rate')) * 100:+.1f} pp | "
            f"{m(d, 'workload_gini') - m(full, 'workload_gini'):+.3f} | {m(d, 'growth_tickets') - m(full, 'growth_tickets'):+.0f} |"
        )
    ci = results["_ablation_ci"]
    helps = [COMPONENT_LABELS.get(c, c) for c in deltas if deltas[c] - ci[c] > 0]
    hurts = [COMPONENT_LABELS.get(c, c) for c in deltas if deltas[c] + ci[c] < 0]
    neutral = [COMPONENT_LABELS.get(c, c) for c in deltas if COMPONENT_LABELS.get(c, c) not in helps + hurts]
    L += [
        "",
        f"- **Clearly useful** (whole interval above zero): {', '.join(helps) or 'none'}.",
        f"- **No detectable difference** (interval crosses zero): {', '.join(neutral) or 'none'}.",
        f"- **Costly in this simulation** (whole interval below zero): {', '.join(hurts) or 'none'}.",
        "",
        "How to read this:",
        "",
        "- Removing a single dimension usually changes less than the noise, so most intervals cross zero. Seeing them clearly would need "
        "more seeds or a stronger effect in the simulation.",
        "- **Fatigue and growth** deliberately trade a little efficiency for people's long-term state. The simulator does not model burnout, "
        "attrition or skill growth, so here they can only show their cost, never their benefit. Keeping them is a conscious trade-off.",
        "- **SLA breach risk** and **customer waiting cost** both price waiting and partly overlap, so when one is removed the other covers for it.",
        "- The **complexity** hint is wrong 20% of the time. A feature is only worth using in a decision if it is accurate enough.",
        "",
        "That is the value of an ablation: it shows each dimension's real contribution instead of assuming that more dimensions are better.",
        "",
        "## 4. When does learning from outcomes help?",
        "",
        "![learning](figures/v3_learning.png)",
        "",
        "| Skill matrix error | No learning: cost per ticket | Learning: cost per ticket | Hand-off risk error (matrix only) | Hand-off risk error (learned) |",
        "|---|---|---|---|---|",
    ]
    for sd, d in lr.items():
        L.append(
            f"| ±{sd} | {m(d['no learning'], 'outcome_cost_per_ticket'):.0f} | {m(d['learning'], 'outcome_cost_per_ticket'):.0f} | "
            f"{m(d['learning'], 'skill_error_declared'):.3f} | {m(d['learning'], 'skill_error_learned'):.3f} |"
        )
    L += [
        "",
        "The two right-hand columns show that learning does give the system a much better picture of each person's real hand-off risk. "
        "The two left-hand columns show how much of that turns into business value, which depends on how wrong the matrix was and how many "
        "bad matches the hard constraints already block. A classic finding: **a more accurate model is not automatically a better decision**.",
        "",
        "## 5. Reserving capacity for Sev A: an idea the data rejected",
        "",
        "Intuitively, \"always keep an expert free for urgent tickets\" sounds right. It was built as a component of the expected cost: "
        "when an ordinary ticket would take an expert's last free slot, the engine adds the probability that a Sev A only that expert "
        "can handle arrives in the meantime, times a price. Results at different prices:",
        "",
        "| Reserve price | Outcome cost per ticket | P90 wait | Tier-weighted breach rate | Sev A breach rate |",
        "|---|---|---|---|---|",
    ]
    for price, d in results.get("reserve_price", {}).items():
        L.append(f"| {price} | {m(d, 'outcome_cost_per_ticket'):.0f} | {m(d, 'wait_p90'):.0f} | {m(d, 'weighted_breach_rate'):.1%} | {m(d, 'sla_breach_rate_sev_a'):.1%} |")
    L += [
        "",
        "The higher the price, the worse everything gets, and the Sev A breach rate does not improve. Each engineer's queue already lets "
        "Sev A jump ahead, so the first free slot goes to it anyway; holding a slot empty only makes other tickets wait longer. "
        "The component ships switched off (`reserve_cost: 0`); the code stays, because it may help where queues have no priority. "
        "**Letting data overturn an intuition matters more than thinking of many dimensions.**",
        "",
        "## 6. What this report cannot tell you",
        "",
        "- The prices (breach penalties, waiting cost) are set by people. Different prices can change the conclusions; "
        "a real launch needs prices agreed with the business.",
        "- Fatigue, growth and fairness protect people, which the simulator can only partly measure (no burnout or attrition).",
        "- Learning only happens for people who receive tickets: someone whose matrix score is below a hard threshold never gets the chance "
        "to prove otherwise (the exploration problem, see `docs/design-decisions.md`).",
        "",
        f"_Runtime: {results.get('runtime_seconds', '?')} s._",
        "",
    ]
    return "\n".join(L)
