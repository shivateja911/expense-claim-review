"""The agent loop: Claude Agent SDK, two MCP servers, a reviewer and a reply-writer subagent."""
from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass, field

from claude_agent_sdk import (AgentDefinition, AssistantMessage, ClaudeAgentOptions,
                              ClaudeSDKClient, ResultMessage, SystemMessage, TextBlock,
                              ToolUseBlock)

from . import config
from .claim_store import load_claim
from .hooks import (ALLOWED_TOOLS, BLOCKED_BUILTINS, WRITER_AGENT, WRITER_TOOLS, audit,
                    build_hooks)
from .policy_data import PolicyData
from .prompts import REVIEWER_PROMPT, WRITER_PROMPT
from .state import SessionState, load_decision, load_state, now, save_state
from .tools import RunContext, build_claims_server


class AgentError(RuntimeError):
    pass


@dataclass
class TurnResult:
    claim_id: str
    text: str = ""
    cost_usd: float = 0.0
    num_turns: int = 0
    tool_calls: int = 0
    session_id: str | None = None
    decision: dict | None = None
    decision_changed: bool = False
    error: str | None = None
    tools_available: list = field(default_factory=list)
    mcp_servers: list = field(default_factory=list)


def build_options(ctx: RunContext, resume: str | None, stderr_lines: list) -> ClaudeAgentOptions:
    followup = ctx.mode == "followup"
    return ClaudeAgentOptions(
        model=config.MODEL,
        system_prompt=REVIEWER_PROMPT,
        # Allow-list: the only built-in tool is Agent (to start the reply writer).
        tools=["Agent"],
        allowed_tools=ALLOWED_TOOLS,
        disallowed_tools=BLOCKED_BUILTINS,
        permission_mode="dontAsk",  # anything not allowed above is refused, never prompted
        mcp_servers={
            "inbox": {"type": "stdio", "command": sys.executable,
                      "args": ["-m", "claimreviewer.inbox_server"],
                      "env": {"CLAIMS_INBOX": str(config.INBOX), "PYTHONPATH": str(config.ROOT)}},
            "claims": build_claims_server(ctx),
        },
        strict_mcp_config=True,
        setting_sources=[],  # no user or project settings, hooks or memory files
        skills=[],
        agents={WRITER_AGENT: AgentDefinition(
            description="Writes and submits the draft reply to the employee for the current claim.",
            prompt=WRITER_PROMPT, tools=list(WRITER_TOOLS), model=config.WRITER_MODEL,
            maxTurns=6, background=False)},
        hooks=build_hooks(ctx),
        max_turns=config.FOLLOWUP_MAX_TURNS if followup else config.MAX_TURNS,
        max_budget_usd=config.FOLLOWUP_MAX_BUDGET_USD if followup else config.MAX_BUDGET_USD,
        resume=resume,
        cwd=str(config.ROOT),
        verbatim_prompts=True,  # a pasted "@/path" is never expanded into a file read
        env={
            "CLAUDE_CONFIG_DIR": str(config.CLAUDE_HOME),  # transcripts stay in the project
            "ENABLE_TOOL_SEARCH": "false",
            "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "MCP_CONNECTION_NONBLOCKING": "0",
        },
        stderr=stderr_lines.append,
    )


async def _run(ctx: RunContext, prompt: str, resume: str | None) -> TurnResult:
    result = TurnResult(claim_id=ctx.claim_id)
    texts: list[str] = []
    stderr_lines: list[str] = []
    try:
        async with asyncio.timeout(config.TIMEOUT_SECONDS):
            async with ClaudeSDKClient(options=build_options(ctx, resume, stderr_lines)) as client:
                await client.query(prompt)
                async for message in client.receive_response():
                    if isinstance(message, SystemMessage) and message.subtype == "init":
                        result.tools_available = message.data.get("tools", [])
                        result.mcp_servers = message.data.get("mcp_servers", [])
                        ctx.state.session_id = message.data.get("session_id") or ctx.state.session_id
                        ctx.persist()
                    elif isinstance(message, AssistantMessage):
                        if message.error:
                            result.error = f"Model API error: {message.error}"
                        for block in message.content:
                            # A tool that was never offered is refused before any hook runs: log it here.
                            if isinstance(block, ToolUseBlock) and block.name not in (*ALLOWED_TOOLS, "Task"):
                                audit(ctx, "blocked", block.name, {"session_id": ctx.state.session_id},
                                      input=block.input, reason="Not on the allow-list; the tool is not available.")
                        if message.parent_tool_use_id is None:
                            for block in message.content:
                                if isinstance(block, TextBlock) and block.text.strip():
                                    texts.append(block.text.strip())
                                    ctx.events({"event": "text", "text": block.text.strip()})
                    elif isinstance(message, ResultMessage):
                        result.cost_usd = message.total_cost_usd or 0.0
                        result.num_turns = message.num_turns
                        ctx.state.session_id = message.session_id or ctx.state.session_id
                        if message.subtype == "error_max_turns":
                            result.error = "Stopped: the turn limit was reached."
                        elif message.subtype == "error_max_budget_usd":
                            result.error = "Stopped: the spending limit was reached."
                        elif message.is_error and not result.error:
                            detail = message.result or "; ".join(message.errors or []) or message.subtype
                            result.error = f"The agent run failed: {detail}"
                        elif message.result:
                            result.text = message.result
    except TimeoutError:
        result.error = f"Stopped: the run took longer than {config.TIMEOUT_SECONDS:.0f} seconds."
    except Exception as exc:  # CLI or connection failure
        if not result.error:
            tail = " | ".join(stderr_lines[-3:])
            result.error = f"The agent could not run ({type(exc).__name__}: {exc}). {tail}".strip()
    result.text = result.text or (texts[-1] if texts else "")
    result.session_id = ctx.state.session_id
    result.tool_calls = ctx.tool_calls
    return result


def _finish(ctx: RunContext, result: TurnResult, message: str) -> TurnResult:
    result.decision = load_decision(config.OUTBOX, ctx.claim_id)
    result.decision_changed = ctx.saved_this_turn
    ctx.state.total_cost_usd = round(ctx.state.total_cost_usd + result.cost_usd, 6)
    ctx.state.turns.append({
        "at": now(), "mode": ctx.mode, "reviewer": message or None, "assistant": result.text,
        "cost_usd": round(result.cost_usd, 6), "turns": result.num_turns,
        "tool_calls": result.tool_calls, "decision_saved": ctx.saved_this_turn, "error": result.error,
    })
    ctx.persist()
    ctx.events({"event": "done", "error": result.error, "cost_usd": result.cost_usd})
    return result


def _require_credentials() -> None:
    if not config.has_credentials():
        raise AgentError("No API credentials. Copy .env.example to .env and set ANTHROPIC_API_KEY.")


async def review_claim_async(claim_id: str, on_event=None) -> TurnResult:
    """Starts a fresh review (and a fresh session) for one claim."""
    config.ensure_dirs()
    load_claim(config.INBOX, claim_id)  # fail early, without spending, on a bad id or file
    _require_credentials()
    state = SessionState(claim_id=claim_id)
    save_state(config.SESSIONS, state)
    ctx = RunContext(claim_id, state, PolicyData(config.DATA_DIR), "review", model=config.MODEL,
                     events=on_event or (lambda e: None))
    # Only the id is passed in: the agent must read the claim through its tool.
    result = await _run(ctx, f"Review expense claim {claim_id}.", resume=None)
    if not result.error and not ctx.saved_this_turn:
        result.error = "The review ended without saving a decision. Run it again."
    return _finish(ctx, result, "")


async def follow_up_async(claim_id: str, message: str, on_event=None,
                          receipt_received: bool = False) -> TurnResult:
    """Continues the claim's saved session. Works after the application has been restarted."""
    config.ensure_dirs()
    load_claim(config.INBOX, claim_id)
    state = load_state(config.SESSIONS, claim_id)
    if not state or not state.session_id or not load_decision(config.OUTBOX, claim_id):
        raise AgentError(f"{claim_id} has not been reviewed yet. Review it first.")
    if not message.strip():
        raise AgentError("Type a question about the claim.")
    _require_credentials()
    prompt = f"[Follow-up from the finance reviewer about claim {claim_id}]\n{message.strip()}"
    if receipt_received:
        state.receipt_confirmed_by_reviewer = True
        prompt += ("\n[Application notice: the reviewer has confirmed in the application that the receipt "
                   "was received. Run assess_claim again with the same facts.]")
    ctx = RunContext(claim_id, state, PolicyData(config.DATA_DIR), "followup",
                     reviewer_message=message.strip(), model=config.MODEL,
                     events=on_event or (lambda e: None))
    ctx.persist()
    result = await _run(ctx, prompt, resume=state.session_id)
    return _finish(ctx, result, message.strip())


def review_claim(claim_id: str, on_event=None) -> TurnResult:
    return asyncio.run(review_claim_async(claim_id, on_event))


def follow_up(claim_id: str, message: str, on_event=None, receipt_received: bool = False) -> TurnResult:
    return asyncio.run(follow_up_async(claim_id, message, on_event, receipt_received))
