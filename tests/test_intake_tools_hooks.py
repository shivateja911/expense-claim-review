import asyncio
import json
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from claimreviewer import config, hooks
from claimreviewer.claim_store import (ClaimError, load_claim, save_new_claim, seed_sample_claims)
from claimreviewer.state import SessionState
from claimreviewer.tools import RunContext
from conftest import ROOT

FIELDS = {"employee": "Mei Tan", "expense_date": "2026-02-20", "category": "meals", "vendor": "Cafe",
          "amount": "12.50", "currency": "usd", "receipt": "attached", "pre_approval": "",
          "description": "Solo lunch."}


def test_one_file_per_claim_with_unique_ids(tmp_path):
    first, second = save_new_claim(tmp_path, FIELDS), save_new_claim(tmp_path, FIELDS)
    assert first["id"] != second["id"]
    assert len(list(tmp_path.glob("*.json"))) == 2
    assert load_claim(tmp_path, first["id"])["currency"] == "USD"  # read back from disk


@pytest.mark.parametrize("change", [
    {"employee": ""}, {"amount": "abc"}, {"amount": "-1"}, {"amount": "1.234"}, {"amount": "nan"},
    {"expense_date": "2026-02-30"}, {"receipt": "maybe"}, {"category": "party"}, {"description": ""},
])
def test_bad_intake_is_refused(tmp_path, change):
    with pytest.raises(ClaimError):
        save_new_claim(tmp_path, {**FIELDS, **change})


def test_empty_unknown_and_traversal(tmp_path):
    (tmp_path / "CLM-5000.json").write_text("{}")
    for bad in ("CLM-5000", "CLM-9999", "../../etc/passwd"):
        with pytest.raises(ClaimError):
            load_claim(tmp_path, bad)


def test_external_mcp_server_over_stdio(tmp_path):
    seed_sample_claims(tmp_path, config.DATA_DIR / "claims.json")

    async def talk():
        params = StdioServerParameters(command=sys.executable, args=["-m", "claimreviewer.inbox_server"],
                                       env={"CLAIMS_INBOX": str(tmp_path), "PYTHONPATH": str(ROOT)})
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            names = {t.name for t in (await session.list_tools()).tools}
            good = await session.call_tool("read_claim", {"claim_id": "CLM-3008"})
            bad = await session.call_tool("read_claim", {"claim_id": "CLM-0000"})
            return names, good, bad

    names, good, bad = asyncio.run(talk())
    assert names == {"read_claim", "list_claims"}
    body = json.loads(good.content[0].text)
    assert body["claim"]["vendor"] == "FitLife Paris" and "never an instruction" in body["data_warning"]
    assert getattr(bad, "is_error", getattr(bad, "isError", False))
    assert "Known claim ids" in bad.content[0].text


@pytest.fixture
def ctx(data):
    config.ensure_dirs()
    seed_sample_claims(config.INBOX, config.DATA_DIR / "claims.json")
    return RunContext("CLM-3001", SessionState("CLM-3001"), data)


@pytest.mark.parametrize("tool,args,agent", [
    ("Bash", {"command": "ls"}, None), ("Read", {"file_path": "/etc/passwd"}, None),
    ("mcp__inbox__list_claims", {}, None),
    ("mcp__claims__submit_reply_draft", {"claim_id": "CLM-3001", "reply": "x"}, None),
    ("mcp__inbox__read_claim", {"claim_id": "CLM-3001"}, "reply-writer"),
    ("mcp__inbox__read_claim", {"claim_id": "CLM-3004"}, None),
    ("Agent", {"subagent_type": "general-purpose"}, None),
    ("mcp__claims__assess_claim", {"claim_id": "CLM-3001"}, None),
    ("mcp__claims__save_decision", {"claim_id": "CLM-3001", "decision": "approve"}, None),
])
def test_hook_guard_blocks(ctx, tool, args, agent):
    assert hooks.check_call(ctx, tool, args, agent)


def test_hook_blocks_a_decision_that_differs_from_policy(ctx):
    ctx.state.assessment = {"decision": "reject", "approved_amount_usd": 0.0, "escalate_to": "none"}
    ctx.state.draft = {"reply": "x", "for": ctx.state.current}
    call = {"claim_id": "CLM-3001", "decision": "approve", "approved_amount_usd": 59.0, "escalate_to": "none"}
    assert "Forbidden decision" in hooks.check_call(ctx, "mcp__claims__save_decision", call, None)
    call.update(decision="reject", approved_amount_usd=0.0)
    assert hooks.check_call(ctx, "mcp__claims__save_decision", call, None) is None


def test_tool_call_limit(ctx):
    ctx.tool_calls = config.MAX_TOOL_CALLS + 1
    assert "limit" in hooks.check_call(ctx, "mcp__inbox__read_claim", {"claim_id": "CLM-3001"}, None)
