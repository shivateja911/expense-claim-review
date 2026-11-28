"""Hooks: an audit log of every tool call, and a guard that blocks what the policy forbids."""
from __future__ import annotations

import json

from claude_agent_sdk import HookMatcher

from . import config, guard
from .state import now
from .tools import RunContext

WRITER_AGENT = "reply-writer"
MAIN_TOOLS = (
    "mcp__inbox__read_claim",
    "mcp__claims__search_policy",
    "mcp__claims__get_policy_article",
    "mcp__claims__get_employee_record",
    "mcp__claims__get_past_claims",
    "mcp__claims__convert_currency",
    "mcp__claims__assess_claim",
    "mcp__claims__save_decision",
    "mcp__claims__get_saved_decision",
    "Agent",
)
WRITER_TOOLS = ("mcp__claims__get_reply_brief", "mcp__claims__submit_reply_draft")
ALLOWED_TOOLS = [*MAIN_TOOLS, *WRITER_TOOLS]
BLOCKED_BUILTINS = ["Bash", "Read", "Write", "Edit", "NotebookEdit", "Glob", "Grep",
                    "WebFetch", "WebSearch", "Skill", "mcp__inbox__list_claims"]


def audit(ctx: RunContext, event: str, tool_name: str, hook_input: dict, **extra) -> None:
    entry = {"ts": now(), "claim_id": ctx.claim_id, "mode": ctx.mode,
             "session_id": hook_input.get("session_id"),
             "agent": hook_input.get("agent_type") or "reviewer",
             "event": event, "tool": tool_name, **extra}
    config.LOGS.mkdir(parents=True, exist_ok=True)
    with config.AUDIT_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    ctx.events(entry)


def check_call(ctx: RunContext, tool_name: str, tool_input: dict, agent_type: str | None) -> str | None:
    """Returns the reason to block this call, or None to let it through."""
    if ctx.tool_calls > config.MAX_TOOL_CALLS:
        return f"Tool call limit of {config.MAX_TOOL_CALLS} reached. Stop and report what is unfinished."
    if agent_type == WRITER_AGENT:
        permitted = WRITER_TOOLS
    elif agent_type:
        return f"Unknown agent '{agent_type}'."
    else:
        permitted = MAIN_TOOLS
    if tool_name not in permitted:
        return f"{tool_name} is not on the allow-list for the {agent_type or 'reviewer'} agent."

    claim_id = tool_input.get("claim_id")
    if claim_id is not None and str(claim_id).strip().upper() != ctx.claim_id:
        return f"This session is only for {ctx.claim_id}. Other claims may not be accessed."

    state = ctx.state
    if tool_name == "Agent":
        if tool_input.get("subagent_type") != WRITER_AGENT:
            return f"The only agent you may start is '{WRITER_AGENT}'."
        if not state.assessment:
            return "Run assess_claim before asking for a reply."
    if tool_name == "mcp__claims__assess_claim":
        missing = []
        if not state.claim_read:
            missing.append("read the claim with read_claim")
        if not state.articles_read:
            missing.append("read the applicable policy article(s) with get_policy_article")
        if not state.employee_checked:
            missing.append("look up the employee with get_employee_record")
        if missing:
            return "Before assessing you must: " + "; ".join(missing) + "."
    if tool_name == "mcp__claims__submit_reply_draft" and state.assessment:
        claim = ctx.claim()
        brief = guard.build_brief(claim, state.assessment)
        problems = guard.check_reply(str(tool_input.get("reply", "")), claim, brief, ctx.data)
        if problems:
            return "Reply blocked. Fix and resubmit:\n- " + "\n- ".join(problems)
    if tool_name == "mcp__claims__save_decision":
        if not state.assessment:
            return "Forbidden decision: nothing has been assessed. Run assess_claim first."
        for key in ("decision", "approved_amount_usd", "escalate_to"):
            if tool_input.get(key) != state.assessment[key]:
                return (f"Forbidden decision: {key}={tool_input.get(key)!r} does not match the policy "
                        f"result {state.assessment[key]!r}.")
        if not state.valid_draft():
            return f"There is no accepted reply for this assessment. Use the {WRITER_AGENT} agent first."
    return None


def _preview(value, limit: int = 600) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def build_hooks(ctx: RunContext) -> dict:
    async def pre_tool(hook_input, tool_use_id, context):
        name, args = hook_input["tool_name"], hook_input.get("tool_input") or {}
        ctx.tool_calls += 1
        reason = check_call(ctx, name, args, hook_input.get("agent_type"))
        if reason:
            audit(ctx, "blocked", name, hook_input, input=args, reason=reason)
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": reason}}
        audit(ctx, "call", name, hook_input, input=args)
        if name == "Agent":
            # The reviewer's own wording is replaced, so no claim text can reach the writer.
            fixed = {"subagent_type": WRITER_AGENT, "description": "Write the employee reply",
                     "prompt": f"Write and submit the reply to the employee for claim {ctx.claim_id}.",
                     "run_in_background": False}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                           "updatedInput": fixed}}
        return {}

    async def post_tool(hook_input, tool_use_id, context):
        name = hook_input["tool_name"]
        response = hook_input.get("tool_response")
        audit(ctx, "result", name, hook_input, result=_preview(response),
              duration_ms=hook_input.get("duration_ms"))
        if name == "mcp__inbox__read_claim":
            ctx.state.claim_read = True
        elif name == "mcp__claims__get_employee_record":
            ctx.state.employee_checked = True
        elif name == "mcp__claims__get_policy_article":
            article = str((hook_input.get("tool_input") or {}).get("article_id", "")).strip().upper()
            if article in ctx.data.articles and article not in ctx.state.articles_read:
                ctx.state.articles_read.append(article)
        ctx.persist()
        return {}

    async def tool_failed(hook_input, tool_use_id, context):
        audit(ctx, "error", hook_input["tool_name"], hook_input,
              error=_preview(hook_input.get("error", "")))
        return {}

    async def on_stop(hook_input, tool_use_id, context):
        """Do not let the run end with a missing or stale decision file (one reminder only)."""
        if hook_input.get("stop_hook_active") or ctx.tool_calls > config.MAX_TOOL_CALLS:
            return {}
        if ctx.state.unsaved_change:
            reason = "The latest assessment is not saved. Get a reply from reply-writer, then call save_decision."
        elif ctx.mode == "review" and not ctx.saved_this_turn:
            reason = "The review is not finished: no decision has been saved for this claim."
        else:
            return {}
        audit(ctx, "blocked", "Stop", hook_input, reason=reason)
        return {"decision": "block", "reason": reason}

    return {
        "PreToolUse": [HookMatcher(hooks=[pre_tool], on_failure="block")],
        "PostToolUse": [HookMatcher(hooks=[post_tool])],
        "PostToolUseFailure": [HookMatcher(hooks=[tool_failed])],
        "Stop": [HookMatcher(hooks=[on_stop])],
    }
