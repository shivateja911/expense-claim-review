"""What survives a restart: per-claim session state (sessions/) and decisions (outbox/)."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

DECISION_FIELDS = ("claim_id", "decision", "approved_amount_usd", "policy_refs", "flags",
                   "reply_to_employee", "escalate_to")
HELD = "held_for_approval"
RELEASED_STATUS = "approved_by_reviewer"


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def write_json(path: Path, value) -> None:
    write_atomic(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def fingerprint(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()[:16]


@dataclass
class SessionState:
    claim_id: str
    session_id: str | None = None
    claim_read: bool = False
    employee_checked: bool = False
    articles_read: list = field(default_factory=list)
    receipt_confirmed_by_reviewer: bool = False
    facts: dict | None = None
    assessment: dict | None = None
    draft: dict | None = None            # {"reply": ..., "for": assessment fingerprint}
    saved_fingerprint: str | None = None  # assessment that the outbox file reflects
    turns: list = field(default_factory=list)
    total_cost_usd: float = 0.0

    @property
    def current(self) -> str | None:
        return fingerprint(self.assessment) if self.assessment else None

    @property
    def unsaved_change(self) -> bool:
        return self.assessment is not None and self.current != self.saved_fingerprint

    def valid_draft(self) -> str | None:
        if self.draft and self.draft.get("for") == self.current:
            return self.draft["reply"]
        return None


def load_state(sessions: Path, claim_id: str) -> SessionState | None:
    path = sessions / f"{claim_id}.json"
    if not path.is_file():
        return None
    return SessionState(**json.loads(path.read_text(encoding="utf-8")))


def save_state(sessions: Path, state: SessionState) -> None:
    write_json(sessions / f"{state.claim_id}.json", asdict(state))


def load_decision(outbox: Path, claim_id: str) -> dict | None:
    path = outbox / f"{claim_id}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def save_decision(outbox: Path, state: SessionState, reply: str, note: str,
                  meta: dict) -> dict:
    """Writes the seven policy fields plus the audit detail. Every save re-holds the reply."""
    assessment = state.assessment
    previous = load_decision(outbox, state.claim_id)
    history = []
    if previous:
        history = previous.pop("history", [])
        history.append({k: previous.get(k) for k in
                        (*DECISION_FIELDS, "escalation_reason", "saved_at", "reply_status")})
    record = {
        "claim_id": state.claim_id,
        "decision": assessment["decision"],
        "approved_amount_usd": assessment["approved_amount_usd"],
        "policy_refs": assessment["policy_refs"],
        "flags": assessment["flags"],
        "reply_to_employee": reply,
        "escalate_to": assessment["escalate_to"],
        "escalation_reason": assessment["escalation_reason"],
        "reply_status": HELD,
        "saved_at": now(),
        "reviewer_note": note,
        "audit": {
            "settled_by": assessment["settled_by"],
            "claimed_amount_usd": assessment["claimed_amount_usd"],
            "checks": assessment["checks"],
            "line_items": assessment["line_items"],
            "facts_reported_by_model": state.facts,
            "receipt_confirmed_by_reviewer": state.receipt_confirmed_by_reviewer,
            **meta,
        },
        "history": history,
    }
    write_json(outbox / f"{state.claim_id}.json", record)
    write_atomic(outbox / f"{state.claim_id}.reply.txt", reply.strip() + "\n")
    (outbox / "released" / f"{state.claim_id}.txt").unlink(missing_ok=True)
    state.saved_fingerprint = state.current
    return record


def release_reply(outbox: Path, claim_id: str, approver: str) -> Path:
    """A person releases the held reply. The application still sends nothing to anyone."""
    record = load_decision(outbox, claim_id)
    if not record:
        raise ValueError(f"No saved decision for {claim_id}. Review the claim first.")
    if not approver.strip():
        raise ValueError("Give the name of the person approving the reply.")
    record.update(reply_status=RELEASED_STATUS, released_by=approver.strip(), released_at=now())
    write_json(outbox / f"{claim_id}.json", record)
    target = outbox / "released" / f"{claim_id}.txt"
    write_atomic(target, record["reply_to_employee"].strip() + "\n")
    return target
