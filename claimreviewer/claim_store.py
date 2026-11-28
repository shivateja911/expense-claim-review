"""R1 intake: one JSON file per claim in inbox/. Also used by the external MCP server."""
from __future__ import annotations

import json
import math
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path

CLAIM_ID_RE = re.compile(r"^CLM-\d{4,}$")
CATEGORIES = ("meals", "travel", "equipment", "software", "entertainment", "other")
RECEIPT_VALUES = ("attached", "missing")
FIRST_USER_ID = 4001  # the sample claims use CLM-3001..3010
MAX_DESCRIPTION = 4000


class ClaimError(ValueError):
    """A problem the caller can fix. The message says how."""


def claim_path(inbox: Path, claim_id: str) -> Path:
    if not isinstance(claim_id, str) or not CLAIM_ID_RE.match(claim_id):
        raise ClaimError(f"'{claim_id}' is not a claim id. Claim ids look like CLM-3001.")
    return inbox / f"{claim_id}.json"


def list_claim_ids(inbox: Path) -> list[str]:
    return sorted(p.stem for p in inbox.glob("CLM-*.json") if CLAIM_ID_RE.match(p.stem))


def load_claim(inbox: Path, claim_id: str) -> dict:
    path = claim_path(inbox, claim_id)
    if not path.is_file():
        known = ", ".join(list_claim_ids(inbox)) or "none"
        raise ClaimError(f"No claim {claim_id} in the inbox. Known claim ids: {known}.")
    try:
        claim = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ClaimError(f"The file for {claim_id} is not valid JSON ({exc}).") from exc
    if not isinstance(claim, dict) or not claim:
        raise ClaimError(f"The claim file for {claim_id} is empty.")
    missing = [k for k in ("employee", "expense_date", "submitted_at", "vendor",
                           "amount", "currency", "receipt") if claim.get(k) in (None, "")]
    if missing:
        raise ClaimError(f"Claim {claim_id} is missing required fields: {', '.join(missing)}.")
    return claim


def validate_new_claim(fields: dict) -> dict:
    """Checks the shape of a new claim. Policy questions (unknown employee, unsupported
    currency, missing receipt) are saved and left to the review."""
    errors: list[str] = []

    def text(name: str, required: bool = True, limit: int = 200) -> str:
        value = str(fields.get(name) or "").strip()
        if required and not value:
            errors.append(f"{name} is required")
        if len(value) > limit:
            errors.append(f"{name} is longer than {limit} characters")
        return value

    employee = text("employee")
    vendor = text("vendor")
    description = text("description", limit=MAX_DESCRIPTION)
    category = text("category").lower()
    if category and category not in CATEGORIES:
        errors.append(f"category must be one of: {', '.join(CATEGORIES)}")
    currency = text("currency").upper()
    if currency and not re.match(r"^[A-Z]{3}$", currency):
        errors.append("currency must be a three-letter code such as USD")
    receipt = text("receipt").lower()
    if receipt and receipt not in RECEIPT_VALUES:
        errors.append("receipt must be 'attached' or 'missing'")
    expense_date = text("expense_date")
    if expense_date:
        try:
            expense_date = date.fromisoformat(expense_date).isoformat()
        except ValueError:
            errors.append("expense_date must be a real date written YYYY-MM-DD")
    amount = None
    try:
        amount = float(str(fields.get("amount", "")).replace(",", "").strip())
        if not math.isfinite(amount) or amount <= 0:
            errors.append("amount must be greater than zero")
        elif abs(round(amount, 2) - amount) > 1e-9:
            errors.append("amount can have at most two decimals")
    except ValueError:
        errors.append("amount is required and must be a number")
    submitted_at = str(fields.get("submitted_at") or "").strip()
    if submitted_at:
        try:
            datetime.fromisoformat(submitted_at.replace("Z", "+00:00"))
        except ValueError:
            errors.append("submitted_at must be an ISO date-time")
    else:
        submitted_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if errors:
        raise ClaimError("; ".join(errors) + ".")
    return {
        "employee": employee, "submitted_at": submitted_at, "expense_date": expense_date,
        "category": category, "vendor": vendor, "amount": amount, "currency": currency,
        "receipt": receipt,
        "pre_approval": str(fields.get("pre_approval") or "").strip() or None,
        "description": description,
    }


def _write_new(path: Path, claim: dict) -> None:
    # O_EXCL makes the id unique even if two people submit at the same moment.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(claim, handle, indent=2, ensure_ascii=False)


def save_new_claim(inbox: Path, fields: dict) -> dict:
    claim = validate_new_claim(fields)
    inbox.mkdir(parents=True, exist_ok=True)
    numbers = [int(i[4:]) for i in list_claim_ids(inbox)]
    number = max([FIRST_USER_ID - 1, *numbers]) + 1
    while True:
        record = {"id": f"CLM-{number}", **claim}
        try:
            _write_new(claim_path(inbox, record["id"]), record)
            return record
        except FileExistsError:
            number += 1


def seed_sample_claims(inbox: Path, sample_file: Path) -> list[str]:
    """Copies data/claims.json into the inbox, one file per claim. Existing files are kept."""
    inbox.mkdir(parents=True, exist_ok=True)
    created = []
    for claim in json.loads(sample_file.read_text(encoding="utf-8")):
        try:
            _write_new(claim_path(inbox, claim["id"]), claim)
            created.append(claim["id"])
        except FileExistsError:
            pass
    return created
