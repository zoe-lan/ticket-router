"""Command line entry point.

    python -m ticket_router simulate          # v1: strategy comparison report
    python -m ticket_router demo              # route 6 sample tickets, write emails to outbox/
    python -m ticket_router eval [--with-llm] # v2: classifier evaluation report
    python -m ticket_router impact            # v2: business impact of classifier mistakes
    python -m ticket_router v3                # v3: expected-cost engine, learning, batch matching, ablation
    python -m ticket_router agent-eval        # v3: evaluate the exception agent (needs ANTHROPIC_API_KEY; --base tfidf|llm)
    python -m ticket_router serve             # v3/v4: TA web console + Graph webhook on http://localhost:8000
    python -m ticket_router mcp               # v3: MCP server (stdio) for any MCP client
    python -m ticket_router graph-demo        # v4: mail in -> route -> mail out, with the fake Microsoft 365 tenant
    python -m ticket_router graph-subscribe   # v4: create the real Graph subscription (GRAPH_MODE=live or dryrun)
    python -m ticket_router all [--with-llm]  # simulate + eval + impact + v3 + demo
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import DEFAULT_CONFIG, DEFAULT_TEAM, PROJECT_ROOT, load_config
from .models import load_team

REPORTS = PROJECT_ROOT / "reports"


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(PROJECT_ROOT / ".env")


def cmd_simulate(args, cfg, team) -> None:
    from .experiments import run_v1_experiments
    from .reporting import write_v1_report

    seeds = list(range(1, 4)) if args.quick else None
    results = run_v1_experiments(team, cfg, seeds=seeds)
    path = write_v1_report(results, team, REPORTS)
    print(f"report: {path}")


def cmd_v3(args, cfg, team) -> None:
    from .experiments import run_v3_experiments
    from .reporting import write_v3_report

    seeds = list(range(1, 4)) if args.quick else None
    path = write_v3_report(run_v3_experiments(team, cfg, seeds=seeds), REPORTS)
    print(f"report: {path}")


def cmd_eval(args, cfg, team) -> dict:
    from .evaluation import run_v2_eval
    from .reporting import write_v2_eval_report

    if args.with_llm:
        from .understanding.llm import llm_configured

        ok, msg = llm_configured()
        print(f"[llm] {msg}")
        if not ok:
            raise SystemExit("LLM not configured. Run without --with-llm, or fill in .env first.")
    results = run_v2_eval(with_llm=args.with_llm)
    path = write_v2_eval_report(results, REPORTS)
    print(f"report: {path}")
    return results


def cmd_impact(args, cfg, team) -> None:
    from .evaluation import run_v2_impact
    from .reporting import write_v2_impact_report

    src = REPORTS / "v2_eval_results.json"
    if not src.exists():
        raise SystemExit("Run `python -m ticket_router eval` first (the impact study needs its confusion matrices).")
    eval_results = json.loads(src.read_text(encoding="utf-8"))
    seeds = list(range(1, 4)) if args.quick else None
    impact = run_v2_impact(team, cfg, eval_results, seeds=seeds)
    path = write_v2_impact_report(impact, REPORTS)
    print(f"report: {path}")


def cmd_agent_eval(args, cfg, team) -> None:
    import os

    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("The agent calls the Anthropic Messages API through LangGraph: put ANTHROPIC_API_KEY in .env first.")
    from .agent_eval import run_agent_eval

    print(f"[agent-eval] base classifier: {args.base}")
    print(f"report: {run_agent_eval(team, cfg, REPORTS, limit=args.limit, base=args.base)}")


def cmd_serve(args, cfg, team) -> None:
    import uvicorn

    uvicorn.run("ticket_router.web.app:app_from_env", factory=True, host=args.host, port=args.port)


def cmd_mcp(args, cfg, team) -> None:
    from .mcp_server import main as mcp_main

    mcp_main()


def cmd_graph_demo(args, cfg, team) -> None:
    from .graph_api import GraphNotifier, GraphSettings, MailWebhook, MockGraph, apply_calendars
    from .service import RouterService
    from .store import Store

    settings = GraphSettings(mode="mock", client_state="demo-secret")
    mock = MockGraph(settings)
    svc = RouterService(cfg, team, store=Store(), notifier=GraphNotifier(mock, settings, PROJECT_ROOT / "outbox"), notifier_mode="graph-mock")
    hook = MailWebhook(svc, mock, settings)
    mock.webhook = hook.process
    sub = mock.create_subscription(f"users/{settings.support_mailbox}/mailFolders('inbox')/messages",
                                   "https://example.com/graph/notifications", "https://example.com/graph/lifecycle", settings.client_state, 4000)
    print(f"1. subscription {sub['id'][:8]}... on {sub['resource']}")
    mock.calendars = {"kevin.wang@example.com": "0" * 8 + "2222" + "0" * 20}
    print(f"2. calendars: {apply_calendars(svc, mock, settings)}")
    mails = [("c003@customer.example", "[Sev A] Whole office cannot connect to the VPN", "Connection timeout for everyone since 9:00."),
             ("c017@customer.example", "Invoice shows the wrong VAT number", "Please reissue last month's invoice."),
             ("c088@shop.example", "Orders stopped arriving", "New orders used to appear automatically. Since last night nothing.")]
    print("3. customers write to the support mailbox; Graph notifies our webhook:")
    for sender, subject, body in mails:
        payload = mock.receive_email(sender, subject, body)
        row = svc.store.tickets(limit=1)[0]
        why = "" if row["assignee"] else f" ({svc.store.decisions(row['id'])[-1]['note']})"
        who = f" to {svc.state.engineers[row['assignee']].name}" if row["assignee"] else ""
        print(f"   {row['id']} '{row['title']}' [{row['category']}, conf {row['category_confidence']:.2f}] -> {row['status']}{who}{why}")
    print(f"4. duplicate delivery of the last notification: {hook.process(payload)[0]['status']}")
    print(f"5. emails sent through (fake) Graph: {len(mock.sent)}; copies in outbox/")


def cmd_graph_subscribe(args, cfg, team) -> None:
    from .graph_api import GraphSettings, HttpGraphClient

    s = GraphSettings.from_env()
    if s.mode == "mock":
        raise SystemExit("Set GRAPH_MODE=dryrun or live (and the GRAPH_* settings) in .env first. See docs/graph-and-deployment.md.")
    client = HttpGraphClient(s)
    sub = client.create_subscription(f"users/{s.support_mailbox}/mailFolders('inbox')/messages", f"{s.public_base_url}/graph/notifications",
                                     f"{s.public_base_url}/graph/lifecycle", s.client_state, args.minutes)
    print(f"created subscription {sub['id']} expiring {sub.get('expirationDateTime')}; renew it before then (docs/graph-and-deployment.md).")


def cmd_demo(args, cfg, team) -> None:
    from .demo import run_demo

    if args.classifier == "llm":
        from .understanding.llm import llm_configured

        ok, msg = llm_configured()
        if not ok:
            raise SystemExit(f"LLM not configured: {msg}")
    run_demo(team, cfg, classifier=args.classifier)


def main(argv: list[str] | None = None) -> None:
    _load_env()
    p = argparse.ArgumentParser(prog="ticket_router", description="Support ticket auto-assignment: simulator, demo and evaluation.")
    p.add_argument("--config", default=str(DEFAULT_CONFIG), help="path to config YAML")
    p.add_argument("--team", default=str(DEFAULT_TEAM), help="path to team YAML")
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("simulate", help="v1: compare assignment strategies in the simulator")
    s.add_argument("--quick", action="store_true", help="3 seeds instead of the configured number")

    v3 = sub.add_parser("v3", help="v3: expected-cost engine, learning, batch matching, ablation study")
    v3.add_argument("--quick", action="store_true")

    e = sub.add_parser("eval", help="v2: evaluate ticket classifiers on the hand-written set")
    e.add_argument("--with-llm", action="store_true", help="also evaluate the LLM classifier (needs an API key in .env)")

    i = sub.add_parser("impact", help="v2: replay classifier mistakes in the simulator")
    i.add_argument("--quick", action="store_true")

    d = sub.add_parser("demo", help="route 6 sample tickets and write emails to outbox/")
    d.add_argument("--classifier", choices=["keyword", "ml", "llm", "oracle"], default="keyword")

    ae = sub.add_parser("agent-eval", help="v3: evaluate the exception agent (needs ANTHROPIC_API_KEY)")
    ae.add_argument("--limit", type=int, default=16)
    ae.add_argument("--base", choices=["tfidf", "llm", "keyword"], default="tfidf",
                    help="classifier the plain engine uses (tfidf shows whether the agent catches its mistakes)")

    sv = sub.add_parser("serve", help="v3/v4: TA web console + Graph webhook")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)

    sub.add_parser("mcp", help="v3: MCP server over stdio")
    sub.add_parser("graph-demo", help="v4: end-to-end mail flow with the fake Microsoft 365 tenant")
    gs = sub.add_parser("graph-subscribe", help="v4: create a real Graph subscription")
    gs.add_argument("--minutes", type=int, default=4000)

    a = sub.add_parser("all", help="simulate + eval + impact + v3 + demo")
    a.add_argument("--with-llm", action="store_true")
    a.add_argument("--quick", action="store_true")

    args = p.parse_args(argv)
    cfg = load_config(Path(args.config))
    team = load_team(Path(args.team))

    if args.command == "simulate":
        cmd_simulate(args, cfg, team)
    elif args.command == "v3":
        cmd_v3(args, cfg, team)
    elif args.command == "eval":
        cmd_eval(args, cfg, team)
    elif args.command == "impact":
        cmd_impact(args, cfg, team)
    elif args.command == "demo":
        cmd_demo(args, cfg, team)
    elif args.command == "agent-eval":
        cmd_agent_eval(args, cfg, team)
    elif args.command == "serve":
        cmd_serve(args, cfg, team)
    elif args.command == "mcp":
        cmd_mcp(args, cfg, team)
    elif args.command == "graph-demo":
        cmd_graph_demo(args, cfg, team)
    elif args.command == "graph-subscribe":
        cmd_graph_subscribe(args, cfg, team)
    elif args.command == "all":
        cmd_simulate(args, cfg, team)
        cmd_eval(args, cfg, team)
        cmd_impact(args, cfg, team)
        cmd_v3(args, cfg, team)
        args.classifier = "llm" if args.with_llm else "keyword"
        cmd_demo(args, cfg, team)


if __name__ == "__main__":
    main()
