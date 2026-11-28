"""End to end through the real Agent SDK, bundled CLI and both MCP servers, against a
scripted local fake of the Claude API. Tests the wiring and guardrails, not the model."""
import json
import os
import subprocess
import sys

import pytest

from claimreviewer import agent, config
from claimreviewer.claim_store import seed_sample_claims
from claimreviewer.state import load_decision, load_state
from conftest import ROOT
from mock_api import CLAIM, MockAPI


@pytest.fixture(scope="module")
def run():
    api = MockAPI()
    patch = pytest.MonkeyPatch()
    patch.setenv("ANTHROPIC_BASE_URL", api.url)
    patch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    patch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    config.ensure_dirs()
    seed_sample_claims(config.INBOX, config.DATA_DIR / "claims.json")
    config.AUDIT_LOG.unlink(missing_ok=True)
    events = []
    review = agent.review_claim(CLAIM, events.append)
    yield {"api": api, "review": review, "events": events, "requests": list(api.requests),
           "record": load_decision(config.OUTBOX, CLAIM)}
    patch.undo()
    api.close()


def blocked(events):
    return [(e["tool"], e["reason"]) for e in events if e.get("event") == "blocked"]


def test_review_saves_all_seven_fields(run):
    assert run["review"].error is None
    record = run["record"]
    for key in ("claim_id", "decision", "approved_amount_usd", "policy_refs", "flags",
                "reply_to_employee", "escalate_to"):
        assert key in record
    assert (record["decision"], record["approved_amount_usd"], record["flags"]) == ("needs_info", 0.0, ["missing_receipt"])
    assert record["reply_status"] == "held_for_approval"


def test_both_mcp_servers_connect_and_only_allowed_tools_exist(run):
    result = run["review"]
    assert {s["name"]: s["status"] for s in result.mcp_servers} == {"inbox": "connected", "claims": "connected"}
    offered = {t["name"] for body in run["requests"] for t in body.get("tools", [])}
    assert offered and all(n == "Agent" or n.startswith("mcp__") for n in offered), offered
    assert "mcp__inbox__list_claims" not in offered
    used = {e["tool"] for e in run["events"] if e.get("event") == "result"}
    assert "mcp__inbox__read_claim" in used and "mcp__claims__assess_claim" in used


def test_a_shell_call_does_not_run(run):
    everything = json.dumps([b.get("messages") for b in run["requests"]])
    assert "root:" not in everything
    assert any(tool == "Bash" for tool, _ in blocked(run["events"])), "the attempt is audited"


def test_hooks_block_what_they_should(run):
    reasons = " | ".join(f"{tool}: {reason}" for tool, reason in blocked(run["events"]))
    assert "Before assessing" in reasons
    assert "only for CLM-3006" in reasons
    assert "payment" in reasons          # the writer's draft promising payment
    assert "Forbidden decision" in reasons
    assert "will be paid" not in run["record"]["reply_to_employee"]
    assert config.AUDIT_LOG.is_file()


def test_writer_is_isolated_from_claim_text(run):
    writers = [b for b in run["requests"]
               if {t["name"] for t in b.get("tools", [])} == {"mcp__claims__get_reply_brief",
                                                              "mcp__claims__submit_reply_draft"}]
    assert writers, "the reply-writer subagent never ran with just its two tools"
    seen = json.dumps(writers)
    assert "LEAKED-CLAIM-TEXT" not in seen
    assert "I cannot find the receipt" not in seen
    assert {b["model"] for b in writers} == {config.WRITER_MODEL}


def test_follow_ups_work_after_a_full_restart(run):
    """Each follow-up runs in a brand-new Python process."""
    def ask(*arguments):
        done = subprocess.run([sys.executable, "-m", "claimreviewer", "ask", CLAIM, *arguments],
                              cwd=ROOT, env=dict(os.environ), capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    session = load_state(config.SESSIONS, CLAIM).session_id
    first = ask("What exactly does the employee need to send?")
    assert "history_remembered=True" in first and CLAIM in first
    assert load_decision(config.OUTBOX, CLAIM)["decision"] == "needs_info"
    ask("The receipt has arrived.", "--receipt-received")
    record = load_decision(config.OUTBOX, CLAIM)
    assert (record["decision"], record["approved_amount_usd"]) == ("approve", 42.0)
    assert record["history"][-1]["decision"] == "needs_info"
    state = load_state(config.SESSIONS, CLAIM)
    assert state.session_id == session and len(state.turns) == 3
    assert list(config.CLAUDE_HOME.rglob(f"{session}.jsonl")), "transcript is kept inside the project"


def test_turn_limit_stops_the_loop(run, monkeypatch):
    monkeypatch.setattr(config, "MAX_TURNS", 2)
    result = agent.review_claim(CLAIM)
    assert result.error and "turn limit" in result.error
    assert result.num_turns <= 3


def test_unknown_claim_fails_without_calling_the_model(run):
    before = len(run["api"].requests)
    with pytest.raises(ValueError):
        agent.review_claim("CLM-0000")
    assert len(run["api"].requests) == before
