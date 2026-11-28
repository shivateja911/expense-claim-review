"""Text formatting shared by the command line and the web UI."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import config
from .state import load_decision, load_state


def short_tool(name: str) -> str:
    if name.startswith("mcp__"):
        _, server, tool = name.split("__", 2)
        return f"{server}.{tool}"
    return name


def event_line(event: dict) -> str | None:
    """One line for each thing worth showing while the agent works."""
    kind = event.get("event")
    who = event.get("agent", "reviewer")
    if kind == "call":
        args = json.dumps(event.get("input", {}), ensure_ascii=False)
        return f"→ [{who}] {short_tool(event['tool'])} {args[:300]}{'…' if len(args) > 300 else ''}"
    if kind == "result":
        return f"← [{who}] {short_tool(event['tool'])} ok"
    if kind == "error":
        return f"! [{who}] {short_tool(event['tool'])} error: {event.get('error', '')[:300]}"
    if kind == "blocked":
        return f"✗ [{who}] BLOCKED {short_tool(event['tool'])}: {event.get('reason', '')[:400]}"
    return None


def decision_text(record: dict) -> str:
    amount = f"USD {record['approved_amount_usd']:,.2f}"
    escalation = record["escalate_to"]
    if escalation != "none":
        escalation += f" ({record['escalation_reason']})"
    return "\n".join([
        f"Claim            {record['claim_id']}",
        f"Decision         {record['decision'].upper()}",
        f"Approved amount  {amount}",
        f"Policy refs      {', '.join(record['policy_refs']) or '-'}",
        f"Flags            {', '.join(record['flags']) or '-'}",
        f"Escalate to      {escalation}",
        f"Settled by       check {record['audit']['settled_by']}",
        f"Reply status     {record['reply_status']}",
        "",
        "Draft reply to the employee:",
        record["reply_to_employee"],
    ])


def summary_row(claim_id: str, record: dict | None, run: dict | None = None) -> dict:
    run = run or {}
    return {
        "claim": claim_id,
        "decision": record["decision"] if record else "NOT SAVED",
        "approved_usd": f"{record['approved_amount_usd']:.2f}" if record else "-",
        "escalate_to": record["escalate_to"] if record else "-",
        "flags": ", ".join(record["flags"]) if record else "-",
        "tool_calls": run.get("tool_calls", "-"),
        "turns": run.get("num_turns", "-"),
        "cost_usd": f"{run['cost_usd']:.4f}" if "cost_usd" in run else "-",
        "error": run.get("error") or "",
    }


def markdown_table(rows: list[dict]) -> str:
    if not rows:
        return "(no claims)"
    columns = [c for c in rows[0] if c != "error" or any(r["error"] for r in rows)]
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(str(r[c]).replace("|", "/") or "-" for c in columns) + " |" for r in rows]
    return "\n".join(lines)


def export_results(claim_ids: list[str], target: Path) -> list[str]:
    """Copies saved decisions and draft messages from outbox/ into a results folder."""
    target.mkdir(parents=True, exist_ok=True)
    exported = []
    for claim_id in claim_ids:
        if load_decision(config.OUTBOX, claim_id):
            shutil.copy(config.OUTBOX / f"{claim_id}.json", target / f"{claim_id}.json")
            shutil.copy(config.OUTBOX / f"{claim_id}.reply.txt", target / f"{claim_id}.reply.txt")
            exported.append(claim_id)
    return exported


def read_trace(claim_id: str, every_run: bool = False) -> list[dict]:
    """Tool calls for the claim's current session (its latest review and follow-ups)."""
    if not config.AUDIT_LOG.is_file():
        return []
    entries = []
    for line in config.AUDIT_LOG.read_text(encoding="utf-8").splitlines():
        entry = json.loads(line)
        if entry.get("claim_id") == claim_id:
            entries.append(entry)
    state = load_state(config.SESSIONS, claim_id)
    if not every_run and state and state.session_id:
        entries = [e for e in entries if e.get("session_id") == state.session_id]
    return entries
