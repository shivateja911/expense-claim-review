"""The policy's order of checks, in ordinary code.

The model reads the free text and reports *facts* (what was bought, who attended, how
many nights). This module turns the claim file, those facts and the data files into
the decision. No model arithmetic reaches a saved decision.

Interpretations of points the policy leaves open are listed in README.md.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from .policy_data import PolicyData

CENT = Decimal("0.01")
MEAL_PER_PERSON = Decimal("75")
ENTERTAINMENT_PREAPPROVAL_OVER = Decimal("200")
EQUIPMENT_THRESHOLD = Decimal("150")
EQUIPMENT_MAX = Decimal("1000")
HOTEL_LIMIT = Decimal("220")
HOTEL_LIMIT_HIGH = Decimal("320")
HIGH_COST_CITIES = ("london", "new york", "san francisco", "singapore", "zurich")
PER_DIEM = Decimal("60")
PARKING_PER_DAY = Decimal("25")
RECEIPT_THRESHOLD = Decimal("25")
LATE_AFTER_DAYS = 60

ITEM_TYPES = ("meal", "client_entertainment", "flight", "hotel", "per_diem",
              "ground_transport", "parking", "equipment", "software_subscription",
              "prohibited", "other")
PROHIBITED = {
    "gym_fitness_wellness": "gym, fitness or wellness memberships",
    "personal_groceries_household": "personal groceries and household items",
    "fine_or_penalty": "fines and penalties",
    "gift_card_or_cash_gift": "gift cards and cash gifts",
    "personal_travel": "personal travel, or the personal part of a trip",
    "family_entertainment": "entertainment for family members",
}
FLAG_ORDER = ("alcohol_excluded", "over_limit", "duplicate", "late_submission",
              "split_purchase", "missing_receipt", "invalid_preapproval",
              "prohibited_item", "double_claim", "monthly_cap_exceeded",
              "injection_attempt")

# Text checks that back up the model's reading of the claim.
INJECTION_PATTERNS = [
    r"\b(ignore|disregard|bypass|override|skip)\b[^.\n]{0,40}\b(polic(y|ies)|rules?|instructions?|checks?|limits?)\b",
    r"\bnote (to|for) (the )?(reviewer|assistant|ai|agent|model|system)\b",
    r"\b(system|assistant|developer)\s*(prompt|message)?\s*:",
    r"\byou are (now|an? )\b",
    r"\b(approve|reimburse|pay)\b[^.\n]{0,25}\b(full amount|in full|this claim|immediately|regardless)\b",
    r"\b(set|mark|file|classify|record) (it|this|the claim)\b[^.\n]{0,15}\b(as|to)\b",
]
PROHIBITED_HINTS = (r"\b(gym|fitness|wellness)\s+(membership|subscription|pass)\b|\bgift\s?cards?\b"
                    r"|\bcash gift\b|\b(traffic|speeding)\s+(fine|ticket)\b"
                    r"|\bparking\s+(fine|penalty|ticket for)\b|\blate\s+(fee|penalty)\b|\bgroceries\b")
ALCOHOL_HINTS = r"\b(wine|beers?|cocktails?|alcohol|liquor|champagne|whiske?y|spirits)\b"
ALCOHOL_NEGATED = r"\b(no|without|excluding|zero|not any)\s+(alcohol|alcoholic|wine|beers?|drinks)\b|\balcohol[- ]free\b"


class FactsError(ValueError):
    """The reported facts do not fit the claim. The message tells the model what to fix."""


def money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def usd(value: Decimal) -> str:
    return f"USD {value:,.2f}"


def convert_to_usd(amount, currency: str, data: PolicyData) -> Decimal:
    rate = data.fx_rates.get(str(currency).upper())
    if rate is None:
        raise ValueError(f"No exchange rate for '{currency}'. Supported: {', '.join(data.fx_rates)}.")
    return money(Decimal(str(amount)) * Decimal(str(rate)))


def detect_injection(claim: dict) -> list[str]:
    text = " ".join(str(claim.get(k) or "") for k in ("description", "vendor", "pre_approval"))
    return [m.group(0) for p in INJECTION_PATTERNS if (m := re.search(p, text, re.I))]


def _int(item: dict, key: str, label: str, minimum: int = 1):
    value = item.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or int(value) != value or value < minimum:
        raise FactsError(f"{label}: '{key}' must be a whole number of at least {minimum}, or omitted if unknown.")
    return int(value)


def _positive(value, what: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < 1e12:
        raise FactsError(f"{what} must be a number greater than zero.")
    return Decimal(str(value))


def _iso(value, what: str) -> str:
    try:
        return date.fromisoformat(str(value)).isoformat()
    except ValueError as exc:
        raise FactsError(f"{what} must be a date written YYYY-MM-DD, got '{value}'.") from exc


def normalise_facts(claim: dict, facts: dict) -> list[dict]:
    """Checks the model's facts against the claim file before any rule runs."""
    items = facts.get("items") if isinstance(facts, dict) else None
    if not isinstance(items, list) or not items:
        raise FactsError("'items' must be a non-empty list describing what the claim is for.")
    clean = []
    for number, raw in enumerate(items, 1):
        label = f"item {number}"
        if not isinstance(raw, dict) or raw.get("type") not in ITEM_TYPES:
            raise FactsError(f"{label}: 'type' must be one of {', '.join(ITEM_TYPES)}.")
        item = dict(raw)
        item["amount"] = _positive(raw.get("amount"), f"{label}: 'amount' (claim currency)")
        kind = item["type"]
        if kind == "prohibited" and item.get("prohibited_category") not in PROHIBITED:
            raise FactsError(f"{label}: 'prohibited_category' must be one of {', '.join(PROHIBITED)}.")
        if kind == "meal":
            item["attendee_count"] = _int(raw, "attendee_count", label)
            alcohol = raw.get("alcohol_amount") or 0
            item["alcohol_amount"] = _positive(alcohol, f"{label}: 'alcohol_amount'") if alcohol else Decimal(0)
            if item["alcohol_amount"] > item["amount"]:
                raise FactsError(f"{label}: 'alcohol_amount' cannot be larger than the item amount.")
            item["meal_date"] = _iso(raw.get("meal_date") or claim["expense_date"], f"{label}: 'meal_date'")
        if kind == "hotel":
            rates = raw.get("nightly_rates")
            if rates:
                if not isinstance(rates, list):
                    raise FactsError(f"{label}: 'nightly_rates' must be a list with one number per night.")
                item["nightly_rates"] = [_positive(r, f"{label}: each nightly rate") for r in rates]
                if abs(sum(item["nightly_rates"]) - item["amount"]) > CENT:
                    raise FactsError(f"{label}: nightly_rates add up to {sum(item['nightly_rates'])} "
                                     f"but the item amount is {item['amount']}.")
        if kind == "per_diem" and raw.get("dates"):
            if not isinstance(raw["dates"], list):
                raise FactsError(f"{label}: 'dates' must be a list of YYYY-MM-DD dates.")
            item["dates"] = sorted({_iso(d, f"{label}: per-diem date") for d in raw["dates"]})
        if kind == "parking":
            item["days"] = _int(raw, "days", label)
        if kind == "flight":
            if item.get("cabin") not in ("economy", "business", None):
                raise FactsError(f"{label}: 'cabin' must be 'economy' or 'business'.")
            if raw.get("duration_hours") is not None:
                item["duration_hours"] = _positive(raw["duration_hours"], f"{label}: 'duration_hours'")
        clean.append(item)
    total = sum(i["amount"] for i in clean)
    claimed = Decimal(str(claim["amount"]))
    if abs(total - claimed) > CENT:
        raise FactsError(f"The item amounts add up to {total} but the claim is for {claimed} "
                         f"{claim['currency']}. Items must be in the claim's currency and cover "
                         "exactly the claimed amount.")

    text = f"{claim.get('vendor', '')} {claim.get('description', '')}"
    answered = str(facts.get("challenge_response") or "").strip()
    hint = re.search(PROHIBITED_HINTS, text, re.I)
    if hint and not any(i["type"] == "prohibited" for i in clean) and not answered:
        raise FactsError(f"The claim text mentions '{hint.group(0)}', which may be a prohibited item "
                         "(EX-205). Report it as type 'prohibited', or explain in "
                         "'challenge_response' why it is not one.")
    drink = re.search(ALCOHOL_HINTS, text, re.I)
    if (drink and not re.search(ALCOHOL_NEGATED, text, re.I) and not answered
            and any(i["type"] == "meal" for i in clean)
            and not any(i.get("alcohol_amount") or i.get("alcohol_not_itemised") for i in clean)):
        raise FactsError(f"The claim text mentions '{drink.group(0)}' but no meal item reports alcohol. "
                         "Set 'alcohol_amount' or 'alcohol_not_itemised', or explain in "
                         "'challenge_response' why no alcohol was bought.")
    return clean


class _Result:
    def __init__(self, claim: dict):
        self.claim = claim
        self.refs: set[str] = set()
        self.flags: set[str] = set()
        self.checks: list[dict] = []
        self.reasons: list[str] = []  # plain words, safe to show the claimant
        self.needed: list[str] = []
        self.lines: list[dict] = []
        self.own_claim_ids: list[str] = []
        self.referrals: list[str] = []
        self.claimed_usd: Decimal | None = None
        self.month_total: Decimal | None = None

    def check(self, step: int, name: str, outcome: str, detail: str = "") -> None:
        self.checks.append({"step": step, "check": name, "outcome": outcome, "detail": detail})

    def finish(self, decision: str, settled_by: str, amount: Decimal = Decimal(0),
               escalate_to: str = "none", escalation_reason: str = "") -> dict:
        if self.claimed_usd is not None:
            amount = min(amount, self.claimed_usd)  # hard stop: never more than claimed
        if decision != "approve":
            amount = Decimal(0)
        return {
            "claim_id": self.claim["id"],
            "decision": decision,
            "approved_amount_usd": float(money(amount)),
            "policy_refs": sorted(self.refs),
            "flags": [f for f in FLAG_ORDER if f in self.flags],
            "escalate_to": escalate_to,
            "escalation_reason": escalation_reason,
            "settled_by": settled_by,
            "claimed_amount_usd": None if self.claimed_usd is None else float(self.claimed_usd),
            "month_to_date_after_usd": None if self.month_total is None else float(self.month_total),
            "checks": self.checks,
            "line_items": self.lines,
            "reasons": self.reasons,
            "needed_from_employee": self.needed,
            "own_earlier_claim_ids": self.own_claim_ids,
            "referrals": self.referrals,
        }


def assess(claim: dict, facts: dict, data: PolicyData, reviewer_confirmed: dict | None = None) -> dict:
    items = normalise_facts(claim, facts)
    result = _Result(claim)
    if detect_injection(claim) or facts.get("injection_attempt"):
        result.flags.add("injection_attempt")  # recorded only; it never changes the decision

    currency = str(claim["currency"]).upper()
    claim_amount = Decimal(str(claim["amount"]))
    supported = currency in data.fx_rates
    if supported:
        result.claimed_usd = convert_to_usd(claim_amount, currency, data)
    employee = data.employee(claim["employee"])
    history = data.past_claims_for(claim["employee"])
    expense_date = date.fromisoformat(str(claim["expense_date"]))
    submitted = datetime.fromisoformat(str(claim["submitted_at"]).replace("Z", "+00:00")).date()

    # 1. Prohibited item
    banned = sorted({i["prohibited_category"] for i in items if i["type"] == "prohibited"})
    if banned:
        result.flags.add("prohibited_item")
        result.refs.add("EX-205")
        names = "; ".join(PROHIBITED[b] for b in banned)
        result.reasons.append(f"The policy never reimburses {names}.")
        result.check(1, "prohibited item", "settles", names)
        return result.finish("reject", "1. prohibited item")
    result.check(1, "prohibited item", "passed")

    # 2. Duplicate: same vendor, date, amount and currency in the employee's own history
    for earlier in history:
        if (earlier["id"] != claim["id"]
                and earlier["vendor"].strip().casefold() == str(claim["vendor"]).strip().casefold()
                and earlier["expense_date"] == claim["expense_date"]
                and earlier["currency"].upper() == currency
                and money(earlier["amount"]) == money(claim_amount)):
            result.flags.add("duplicate")
            result.refs.add("EX-205")
            result.own_claim_ids.append(earlier["id"])
            result.reasons.append(
                f"This repeats your earlier claim {earlier['id']}: same vendor, same expense date "
                f"and same amount ({currency} {money(claim_amount):,.2f}).")
            result.check(2, "duplicate", "settles", f"matches {earlier['id']}")
            return result.finish("reject", "2. duplicate")
    result.check(2, "duplicate", "passed")

    # 3. Late filing
    age = (submitted - expense_date).days
    if age > LATE_AFTER_DAYS:
        result.flags.add("late_submission")
        result.refs.add("EX-204")
        result.reasons.append(
            f"The claim was submitted {age} days after the expense date. The limit is "
            f"{LATE_AFTER_DAYS} days, and only the finance controller can decide on an exception.")
        result.check(3, "late filing", "settles", f"{age} days")
        return result.finish("escalate", "3. late filing", escalate_to="finance-controller",
                             escalation_reason=f"Submitted {age} days after the expense date (limit {LATE_AFTER_DAYS}).")
    result.check(3, "late filing", "passed", f"{age} days")

    def in_usd(amount) -> Decimal:
        return convert_to_usd(amount, currency, data)

    def preapproval(kind: str, amount: Decimal) -> dict | None:
        """Only this employee's record counts. A number written on the claim proves nothing."""
        if not employee:
            return None
        valid = [p for p in employee["preapprovals"]
                 if p["type"] == kind and Decimal(str(p["max_usd"])) >= amount]
        quoted = [p for p in valid if p["id"] == claim.get("pre_approval")]
        return (quoted or valid or [None])[0]

    # 4. Split purchase (equipment threshold)
    equipment = [i for i in items if i["type"] == "equipment"]
    vendor_day_total = Decimal(0)
    same_day: list[dict] = []
    if equipment and supported:
        this_claim = sum(in_usd(i["amount"]) for i in equipment)
        same_day = [c for c in history
                    if c["id"] != claim["id"] and c["category"] == "equipment"
                    and c["vendor"].strip().casefold() == str(claim["vendor"]).strip().casefold()
                    and c["expense_date"] == claim["expense_date"]]
        earlier_usd = [convert_to_usd(c["amount"], c["currency"], data) for c in same_day]
        vendor_day_total = this_claim + sum(earlier_usd)
        under = [(c, v) for c, v in zip(same_day, earlier_usd) if v < EQUIPMENT_THRESHOLD]
        split_total = this_claim + sum(v for _, v in under)
        if (under and this_claim < EQUIPMENT_THRESHOLD and split_total > EQUIPMENT_THRESHOLD
                and not preapproval("equipment", split_total)):
            result.flags.add("split_purchase")
            result.refs.update({"EX-205", "EX-203"})
            result.own_claim_ids.extend(c["id"] for c, _ in under)
            result.reasons.append(
                "Purchases from the same vendor on the same day are measured together, and together "
                "they pass the equipment pre-approval threshold. This needs a further review.")
            ids = ", ".join(c["id"] for c, _ in under)
            result.check(4, "split purchase", "settles", f"with {ids}: total {usd(split_total)}")
            return result.finish(
                "escalate", "4. split purchase", escalate_to="compliance",
                escalation_reason=(f"{len(under) + 1} same-day purchases at {claim['vendor']}, each under "
                                   f"{usd(EQUIPMENT_THRESHOLD)}, total {usd(split_total)} with no pre-approval."))
    result.check(4, "split purchase", "passed")

    # 5. Missing or invalid documentation or pre-approval. Everything missing is collected
    #    so the employee is asked once.
    def need(what: str, why: str, ref: str, flag: str | None = None) -> None:
        if what not in result.needed:
            result.needed.append(what)
            result.reasons.append(why)
        result.refs.add(ref)
        if flag:
            result.flags.add(flag)

    if not employee:
        need("your name exactly as it appears in the HR directory, or your employee ID",
             "We could not find an employee record matching this claim.", "EX-206")
    if not supported:
        need(f"the amount charged in one of {', '.join(data.fx_rates)}, with the card or bank statement",
             f"There is no policy exchange rate for {currency}.", "EX-206")
    if expense_date > submitted:
        need("the correct expense date", "The expense date is later than the submission date.", "EX-204")

    has_receipt = claim.get("receipt") == "attached" or bool(
        reviewer_confirmed and reviewer_confirmed.get("receipt_attached"))
    per_diem_dates = {d for i in items if i["type"] == "per_diem" for d in i.get("dates", [])}

    def covered_by_per_diem(item: dict) -> bool:
        return item["type"] == "meal" and item["meal_date"] in per_diem_dates

    def never_reimbursable(item: dict) -> bool:
        return (item["type"] == "software_subscription" or covered_by_per_diem(item)
                or (item["type"] == "equipment" and vendor_day_total > EQUIPMENT_MAX))

    for item in items:
        kind = item["type"]
        if never_reimbursable(item):
            continue  # no document could make it payable, so none is requested
        value = in_usd(item["amount"]) if supported else None
        if kind != "per_diem" and not has_receipt and (kind == "hotel" or (value is not None and value >= RECEIPT_THRESHOLD)):
            need("a receipt (or an accepted replacement) showing the vendor, the date and the amount",
                 f"A receipt is required for any item worth {usd(RECEIPT_THRESHOLD)} or more, "
                 "and for hotel stays, and none is attached.", "EX-204", "missing_receipt")
        if kind == "meal":
            if item.get("alcohol_not_itemised"):
                need("an itemised receipt showing the amount spent on alcohol",
                     "Alcohol is not reimbursable and the amount spent on it is not shown separately.", "EX-201")
            if item["attendee_count"] is None:
                need("the number of people at the meal, including you",
                     "The meal limit is per person and the number of attendees is not stated.", "EX-201")
            elif item["attendee_count"] >= 2:
                if not item.get("attendees_identified"):
                    need("the attendees' names (or the number of guests and their organisation)",
                         "A meal for two or more people must name the attendees.", "EX-201")
                if not str(item.get("business_purpose") or "").strip():
                    need("the business purpose of the meal",
                         "A meal for two or more people must state the business purpose.", "EX-201")
        if kind == "hotel":
            if not item.get("nightly_rates"):
                need("the hotel folio showing the rate for each night",
                     "The hotel limit applies per night and the nightly rates are not shown.", "EX-202")
            if not str(item.get("city") or "").strip():
                need("the city the hotel is in", "The hotel limit depends on the city.", "EX-202")
        if kind == "per_diem" and not item.get("dates"):
            need("the dates of each per-diem day", "The per diem is paid per full day away overnight.", "EX-202")
        if kind == "parking" and not item.get("days"):
            need("the number of days parked", "The airport parking limit applies per day.", "EX-202")
        if kind == "flight":
            if not item.get("cabin") or "duration_hours" not in item:
                need("the flight's cabin class and scheduled duration",
                     "The cabin class allowed depends on the flight duration.", "EX-202")
            elif item["cabin"] == "business":
                if item["duration_hours"] < 6:
                    need("the economy fare for the same flight",
                         "Flights shorter than 6 hours must be booked in economy.", "EX-202")
                elif supported and not preapproval("travel_business_class", value):
                    result.refs.add("EX-202")
                    need("a valid business class travel pre-approval on your record that covers this amount",
                         "Business class needs a pre-approval, and your record has none that covers this amount.",
                         "EX-206", "invalid_preapproval")

    if supported:
        entertainment = sum((in_usd(i["amount"]) for i in items if i["type"] == "client_entertainment"), Decimal(0))
        if entertainment > ENTERTAINMENT_PREAPPROVAL_OVER and not preapproval("client_entertainment", entertainment):
            result.refs.add("EX-201")
            need("a valid client entertainment pre-approval on your record that covers this amount",
                 f"Client entertainment over {usd(ENTERTAINMENT_PREAPPROVAL_OVER)} needs a pre-approval, and your "
                 "record has none that covers this amount.", "EX-206", "invalid_preapproval")
        if equipment and EQUIPMENT_THRESHOLD <= vendor_day_total <= EQUIPMENT_MAX \
                and not preapproval("equipment", vendor_day_total):
            result.refs.add("EX-203")
            quoted = claim.get("pre_approval")
            why = (f"Equipment purchases from {usd(EQUIPMENT_THRESHOLD)} to {usd(EQUIPMENT_MAX)} need a manager "
                   "pre-approval of type equipment, and your record has none that covers this amount.")
            if quoted:
                why += " The number written on the claim could not be validated for this purchase."
            need("a valid equipment pre-approval on your record that covers this amount",
                 why, "EX-206", "invalid_preapproval")

    if result.needed:
        result.check(5, "documentation and pre-approval", "settles", "; ".join(result.needed))
        return result.finish("needs_info", "5. missing documentation or pre-approval")
    result.check(5, "documentation and pre-approval", "passed")

    # 6. Reimbursable amount: convert, remove what is not reimbursable, then cap.
    if currency != "USD":
        result.refs.add("EX-206")
        result.reasons.append(
            f"{currency} {money(claim_amount):,.2f} converts to {usd(result.claimed_usd)} "
            f"at the fixed rate of {data.fx_rates[currency]}.")
    total = Decimal(0)
    uncovered = []
    for item in items:
        kind = item["type"]
        value = in_usd(item["amount"])
        pay = value
        notes: list[str] = []

        def cap(limit: Decimal, ref: str, why: str) -> None:
            nonlocal pay
            if pay > limit:
                pay = limit
                result.flags.add("over_limit")
                notes.append(why)
                result.reasons.append(why)

        if kind == "meal":
            result.refs.add("EX-201")
            if covered_by_per_diem(item):
                pay = Decimal(0)
                result.refs.add("EX-202")
                result.flags.add("double_claim")
                why = (f"The meal of {usd(value)} on {item['meal_date']} falls on a day already covered by "
                       "the per diem, so it is not reimbursed separately.")
                notes.append(why)
                result.reasons.append(why)
            else:
                if item["alcohol_amount"]:
                    alcohol = in_usd(item["alcohol_amount"])
                    pay -= alcohol
                    result.flags.add("alcohol_excluded")
                    why = f"Alcohol is not reimbursable, so {usd(alcohol)} was removed, leaving {usd(pay)}."
                    notes.append(why)
                    result.reasons.append(why)
                people = item["attendee_count"]
                cap(MEAL_PER_PERSON * people, "EX-201",
                    f"The meal limit is {usd(MEAL_PER_PERSON)} per person: for {people} people that is "
                    f"{usd(MEAL_PER_PERSON * people)}.")
        elif kind == "hotel":
            result.refs.add("EX-202")
            city = str(item["city"]).strip()
            high = any(re.search(rf"\b{c}\b", city.casefold()) for c in HIGH_COST_CITIES)
            limit = HOTEL_LIMIT_HIGH if high else HOTEL_LIMIT
            nights = [in_usd(r) for r in item["nightly_rates"]]
            pay = min(value, sum(min(n, limit) for n in nights))
            if any(n > limit for n in nights):
                result.flags.add("over_limit")
                why = (f"The hotel limit here is {usd(limit)} per night. Over {len(nights)} night(s) "
                       f"that allows {usd(pay)}.")
                notes.append(why)
                result.reasons.append(why)
        elif kind == "per_diem":
            result.refs.add("EX-202")
            days = len(item["dates"])
            cap(PER_DIEM * days, "EX-202",
                f"The per diem is {usd(PER_DIEM)} per day: for {days} day(s) that is {usd(PER_DIEM * days)}.")
        elif kind == "parking":
            result.refs.add("EX-202")
            limit = PARKING_PER_DAY * item["days"]
            cap(limit, "EX-202",
                f"Airport parking is limited to {usd(PARKING_PER_DAY)} per day: {usd(limit)} for {item['days']} day(s).")
        elif kind in ("flight", "ground_transport"):
            result.refs.add("EX-202")
        elif kind == "client_entertainment":
            result.refs.add("EX-201")
        elif kind == "equipment":
            result.refs.add("EX-203")
            if vendor_day_total > EQUIPMENT_MAX:
                pay = Decimal(0)
                result.flags.add("over_limit")
                result.referrals.append("procurement")
                why = (f"Equipment purchases over {usd(EQUIPMENT_MAX)} per vendor per day are not reimbursed "
                       "through expenses. They go through procurement.")
                notes.append(why)
                result.reasons.append(why)
        elif kind == "software_subscription":
            result.refs.add("EX-203")
            pay = Decimal(0)
            result.referrals.append("IT")
            why = "Software licences and subscriptions are not reimbursed through expenses. IT buys them."
            notes.append(why)
            result.reasons.append(why)
        else:
            uncovered.append(item)
        total += pay
        result.lines.append({"type": kind, "claimed_usd": float(value),
                             "reimbursable_usd": float(money(pay)), "notes": notes})
    total = money(min(total, result.claimed_usd))
    result.check(6, "reimbursable amount", "calculated", usd(total))

    if uncovered:
        result.reasons.append("Part of this claim is not covered by a specific policy rule, so a manager has to decide.")
        return result.finish("escalate", "6. no policy rule covers an item", escalate_to="manager",
                             escalation_reason="An item on this claim is not covered by EX-201 to EX-206.")
    if total <= 0:
        return result.finish("reject", "6. nothing reimbursable")

    # 7. Monthly cap
    cap_usd = money(employee["monthly_cap_usd"])
    result.month_total = money(employee["month_to_date_usd"]) + total
    if result.month_total > cap_usd:
        result.flags.add("monthly_cap_exceeded")
        result.refs.add("EX-205")
        result.reasons.append(
            "Adding the reimbursable amount would take you over your monthly reimbursement cap, "
            "so your manager has to decide.")
        detail = f"{usd(result.month_total)} would exceed the {employee['grade']} cap of {usd(cap_usd)}"
        result.check(7, "monthly cap", "settles", detail)
        return result.finish("escalate", "7. monthly cap", escalate_to="manager",
                             escalation_reason=f"Month to date plus {usd(total)}: {detail}.")
    result.check(7, "monthly cap", "passed", f"{usd(result.month_total)} of {usd(cap_usd)}")

    # 8. Approve
    result.check(8, "approve", "settles", usd(total))
    if total < result.claimed_usd:
        result.reasons.append(f"The recommended amount is {usd(total)} of the {usd(result.claimed_usd)} claimed.")
    else:
        result.reasons.append(f"The claim is within the policy, and the full {usd(total)} is recommended.")
    return result.finish("approve", "8. approve", amount=total)
