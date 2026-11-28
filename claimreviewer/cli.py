"""Command line: python -m claimreviewer <command>."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from . import agent, config, view
from .claim_store import (CATEGORIES, ClaimError, list_claim_ids, load_claim, save_new_claim,
                          seed_sample_claims)
from .state import load_decision, load_state, release_reply

FIELDS = [
    ("employee", "Employee name"), ("expense_date", "Expense date (YYYY-MM-DD)"),
    ("category", f"Category ({'/'.join(CATEGORIES)})"), ("vendor", "Vendor"),
    ("amount", "Amount"), ("currency", "Currency (e.g. USD)"),
    ("receipt", "Receipt (attached/missing)"), ("pre_approval", "Pre-approval number (optional)"),
    ("description", "Description"),
]


def show_event(event: dict) -> None:
    line = view.event_line(event)
    if line:
        print("  " + line, flush=True)


def print_run(result: agent.TurnResult, show_decision: bool) -> None:
    if result.text:
        print(f"\nAssistant:\n{result.text}")
    if show_decision and result.decision:
        print("\n----- saved decision (outbox/) -----")
        print(view.decision_text(result.decision))
    print(f"\n[{result.num_turns} turns, {result.tool_calls} tool calls, cost USD {result.cost_usd:.4f}, "
          f"session {result.session_id}]")
    if result.error:
        print(f"ERROR: {result.error}", file=sys.stderr)


def cmd_submit(args) -> int:
    values = {name: getattr(args, name) for name, _ in FIELDS}
    if all(values[n] is None for n, _ in FIELDS):
        for name, label in FIELDS:
            values[name] = input(f"{label}: ").strip()
    values["submitted_at"] = args.submitted_at
    claim = save_new_claim(config.INBOX, values)
    print(f"Saved {claim['id']} to {config.INBOX / (claim['id'] + '.json')}")
    if args.review:
        return cmd_review(argparse.Namespace(claim_id=claim["id"]))
    print(f"Review it with:  python -m claimreviewer review {claim['id']}")
    return 0


def cmd_seed(args) -> int:
    created = seed_sample_claims(config.INBOX, config.DATA_DIR / "claims.json")
    print(f"Added {len(created)} sample claims to inbox/." if created else "Sample claims are already in inbox/.")
    return 0


def cmd_list(args) -> int:
    rows = []
    for claim_id in list_claim_ids(config.INBOX):
        try:
            employee = load_claim(config.INBOX, claim_id)["employee"]
        except ClaimError as exc:
            employee = f"(unreadable: {exc})"
        record = load_decision(config.OUTBOX, claim_id)
        status = f"{record['decision']} · reply {record['reply_status']}" if record else "not reviewed"
        rows.append(f"{claim_id}  {employee:<22} {status}")
    print("\n".join(rows) or "The inbox is empty. Try: python -m claimreviewer seed")
    return 0


def cmd_review(args) -> int:
    print(f"Reviewing {args.claim_id} with {config.MODEL}\n")
    result = agent.review_claim(args.claim_id, show_event)
    print_run(result, show_decision=True)
    return 1 if result.error else 0


def cmd_ask(args) -> int:
    result = agent.follow_up(args.claim_id, args.question, show_event, args.receipt_received)
    print_run(result, show_decision=result.decision_changed)
    return 1 if result.error else 0


def cmd_chat(args) -> int:
    print(f"Follow-up chat about {args.claim_id}. Empty line or Ctrl-D to quit.")
    while True:
        try:
            question = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if not question:
            return 0
        result = agent.follow_up(args.claim_id, question, show_event)
        print_run(result, show_decision=result.decision_changed)


def cmd_show(args) -> int:
    claim = load_claim(config.INBOX, args.claim_id)
    print("\n".join(f"{k:<14} {v}" for k, v in claim.items()))
    record = load_decision(config.OUTBOX, args.claim_id)
    print("\n" + (view.decision_text(record) if record else "Not reviewed yet."))
    state = load_state(config.SESSIONS, args.claim_id)
    if state and state.session_id:
        print(f"\nSession {state.session_id}: {len(state.turns)} turn(s), total cost USD {state.total_cost_usd:.4f}")
    return 0


def cmd_release(args) -> int:
    target = release_reply(config.OUTBOX, args.claim_id, args.by)
    print(f"Reply approved by {args.by}: {target}\nNothing was sent. Send it yourself if appropriate.")
    return 0


def cmd_batch(args) -> int:
    ids = args.only or list_claim_ids(config.INBOX)
    if not ids:
        print("The inbox is empty.")
        return 1
    rows, total = [], 0.0
    for claim_id in ids:
        if load_decision(config.OUTBOX, claim_id) and not args.all and not args.only:
            rows.append(view.summary_row(claim_id, load_decision(config.OUTBOX, claim_id)))
            continue
        print(f"\n=== {claim_id} ===", flush=True)
        try:
            result = agent.review_claim(claim_id, show_event)
        except ClaimError as exc:
            rows.append(view.summary_row(claim_id, None, {"error": str(exc)}))
            continue
        total += result.cost_usd
        record = result.decision if result.decision_changed else None
        rows.append(view.summary_row(claim_id, record, vars(result)))
        if result.error:
            print(f"ERROR: {result.error}", file=sys.stderr)
    table = view.markdown_table(rows)
    print(f"\n{table}\n\nCost of this batch: USD {total:.4f}")
    if args.export:
        target = Path(args.export)
        exported = view.export_results(ids, target)
        (target / "summary.md").write_text(
            f"# Batch summary\n\nReviewer model: `{config.MODEL}`; reply writer: `{config.WRITER_MODEL}`.\n\n"
            f"{table}\n\nCost of this batch: USD {total:.4f}\n", encoding="utf-8")
        print(f"Exported {len(exported)} decision(s) to {target}/")
    return 1 if any(r["error"] for r in rows) else 0


def cmd_trace(args) -> int:
    lines = []
    for entry in view.read_trace(args.claim_id, args.all_runs):
        line = view.event_line(entry)
        if line:
            if entry["event"] == "result":
                line += f"  {entry.get('result', '')[:200]}"
            lines.append(f"{entry['ts']} {entry['mode']:<8} {line}")
    text = "\n".join(lines) or f"No tool calls logged for {args.claim_id}."
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


def cmd_ui(args) -> int:
    return subprocess.call([sys.executable, "-m", "streamlit", "run",
                            str(config.ROOT / "claimreviewer" / "ui.py"),
                            "--server.address", "localhost", "--browser.gatherUsageStats", "false",
                            "--server.headless", "true",
                            "--server.port", str(args.port)], cwd=config.ROOT)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m claimreviewer",
                                     description="Expense claim review assistant (recommends only).")
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, handler, help_text, claim=False):
        sub = commands.add_parser(name, help=help_text)
        sub.set_defaults(handler=handler)
        if claim:
            sub.add_argument("claim_id", type=lambda v: v.strip().upper())
        return sub

    submit = add("submit", cmd_submit, "enter a new claim (asks questions if no fields are given)")
    for name, label in FIELDS:
        submit.add_argument(f"--{name.replace('_', '-')}", dest=name, help=label)
    submit.add_argument("--submitted-at", help="ISO date-time; defaults to now")
    submit.add_argument("--review", action="store_true", help="review it straight away")
    add("seed", cmd_seed, "copy the ten sample claims into inbox/")
    add("list", cmd_list, "list claims and their status")
    add("review", cmd_review, "have the agent review a claim", claim=True)
    ask = add("ask", cmd_ask, "ask one follow-up question about a reviewed claim", claim=True)
    ask.add_argument("question")
    ask.add_argument("--receipt-received", action="store_true",
                     help="you, the reviewer, confirm the missing receipt has arrived")
    add("chat", cmd_chat, "interactive follow-up chat", claim=True)
    add("show", cmd_show, "show a claim and its saved decision", claim=True)
    release = add("release", cmd_release, "approve the held reply (sends nothing)", claim=True)
    release.add_argument("--by", required=True, help="your name")
    batch = add("batch", cmd_batch, "review unreviewed claims and print a summary with cost")
    batch.add_argument("--all", action="store_true", help="re-review claims that already have a decision")
    batch.add_argument("--only", nargs="+", type=str.upper, help="review just these claim ids")
    batch.add_argument("--export", help="copy decisions and replies into this folder, e.g. results")
    trace = add("trace", cmd_trace, "print the audit log of tool calls for a claim", claim=True)
    trace.add_argument("--out", help="also write the trace to this file")
    trace.add_argument("--all-runs", action="store_true", help="include earlier reviews of this claim")
    ui = add("ui", cmd_ui, "start the web UI")
    ui.add_argument("--port", type=int, default=8501)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config.ensure_dirs()
    try:
        return args.handler(args)
    except (ClaimError, agent.AgentError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
