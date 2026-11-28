"""Paths and settings. Everything the application writes stays inside the project folder."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
# CLAIMS_HOME moves the runtime folders (used by the tests so they never touch real claims).
HOME = Path(os.environ.get("CLAIMS_HOME") or ROOT).resolve()
INBOX = HOME / "inbox"
OUTBOX = HOME / "outbox"
RELEASED = OUTBOX / "released"
SESSIONS = HOME / "sessions"
LOGS = HOME / "logs"
AUDIT_LOG = LOGS / "audit.jsonl"
# The Agent SDK keeps conversation transcripts here instead of in ~/.claude.
CLAUDE_HOME = HOME / ".claude_home"


def _number(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


MODEL = os.environ.get("CLAIMS_MODEL") or "claude-sonnet-5-5"
WRITER_MODEL = os.environ.get("CLAIMS_WRITER_MODEL") or "claude-haiku-5-5"
MAX_TURNS = int(_number("CLAIMS_MAX_TURNS", 24))
MAX_BUDGET_USD = _number("CLAIMS_MAX_BUDGET_USD", 0.60)
FOLLOWUP_MAX_TURNS = int(_number("CLAIMS_FOLLOWUP_MAX_TURNS", 16))
FOLLOWUP_MAX_BUDGET_USD = _number("CLAIMS_FOLLOWUP_MAX_BUDGET_USD", 0.40)
MAX_TOOL_CALLS = int(_number("CLAIMS_MAX_TOOL_CALLS", 40))
TIMEOUT_SECONDS = _number("CLAIMS_TIMEOUT_SECONDS", 300)


def ensure_dirs() -> None:
    for path in (INBOX, OUTBOX, RELEASED, SESSIONS, LOGS, CLAUDE_HOME):
        path.mkdir(parents=True, exist_ok=True)


def has_credentials() -> bool:
    names = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
             "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
    return any(os.environ.get(n) for n in names)
