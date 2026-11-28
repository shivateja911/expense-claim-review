"""Code checks for the reply to the employee: the policy's reply rules and hard stops."""
from __future__ import annotations

import json
import re

from .policy_data import PolicyData
from .rules import detect_injection

SIGN_OFF = "Finance Operations"

PAYMENT = [
    r"\b(has|have|had|was|were|is|are|been|being|be|will|shall|'ll)\s+(?:(?:now|already|also|then|soon)\s+)?"
    r"(?:(?:be|been|being|get)\s+)?(paid|reimbursed|refunded|transferred|deposited|credited)\b",
    r"\b(approved|scheduled|queued|processed|released|cleared)\s+for\s+(payment|reimbursement|payroll)\b",
    r"\b(payment|reimbursement|refund)\s+(date|on|by|will|is (on|due|scheduled)|has)\b",
    r"\bpaid\s+(on|by|in|with|within)\b",
    r"\b(pay ?roll|pay ?cheque|pay ?check|next pay (run|cycle|period)|pay(ment)? (run|cycle)|bank account)\b",
    r"\byou(?:\s+will|'ll|\s+should|\s+can expect to)\s+(?:\w+\s+){0,2}(receive|get|see)\b[^.\n]{0,40}"
    r"\b(money|payment|funds|reimbursement|\$|USD)",
]
# Saying something will NOT be reimbursed is allowed; these negations are removed first.
NEGATED = (r"\b(not|never|cannot be|can't be|won't be|will not be|is not|are not|has not been|"
           r"have not been)\s+(?:be\s+|been\s+)?(reimbursed|paid|refunded)\b")
ACCUSATION = (r"\b(fraud\w*|dishonest\w*|lie[ds]?|lying|liar|fak(e|ed|ing)|scam\w*|deceiv\w*|decepti\w*|"
              r"falsif\w*|fabricat\w*|manipulat\w*|circumvent\w*|evad\w*|misconduct|suspicious\w*|cheat\w*|"
              r"gam(ed|ing) the|deliberate\w*|intentional\w*|inject\w*|tamper\w*|"
              r"split(ting)? (the |your |a |this )?purchases?|split purchase)\b")
OTHER_PEOPLE = (r"\b(another|a different|other)\s+(employee|person|colleague|staff member|team member|"
                r"member of staff|user)(?:'s)?\b|\bsomeone else(?:'s)?\b|\bsomebody else(?:'s)?\b|"
                r"\bbelongs? to\b|\b(your )?colleague(?:'s|s)?\b")
# Stays inside one sentence: a full stop ends it, but the point in "249.00" does not.
SAME_SENTENCE = r"(?:(?!earlier)(?:[^.\n]|\.(?=\d)))"
# The assistant only recommends, so a reply may not announce a refusal as already made.
FINAL_REFUSAL = (r"\b(this|your)\s+(?:new\s+|latest\s+)?(claim|expense|request)\b" + SAME_SENTENCE + r"{0,90}?"
                 r"\b(has been|is|was|are)\s+(?:now\s+|fully\s+|finally\s+)?(rejected|declined|denied|refused)\b|"
                 r"\b(it has been|we have|we've)\s+(?:now\s+)?(rejected|declined|denied|refused)\b")
FINAL_APPROVAL = (r"\b(this|your)\s+(?:new\s+|latest\s+)?(claim|expense|request)\b" + SAME_SENTENCE + r"{0,90}?"
                  r"\b(has been|is|was|are)\s+(?:now\s+|fully\s+|finally\s+)?approved\b")
# The application never contacts anyone, so a reply may not promise that someone will.
PROMISE = (r"\b(we|someone|they|finance operations|(?:a|the|your) (?:finance )?(?:reviewer|manager|team|controller))"
           r"(?:\s+will|\s+shall|'ll)\s+(?:\w+\s+){0,2}?"
           r"(update|contact|notify|inform|e-?mail|call|write to|message|get back|be in touch|follow up|reach out|"
           r"let you know|keep you)\b|"
           r"\byou(?:\s+will|'ll)\s+(?:\w+\s+){0,2}?(hear|be (?:contacted|notified|updated|informed|told))\b")
# Wording that only fits an approval.
APPROVAL_WORDING = (r"\bwe(?:'re| are)? recommend(?:ing|ed|s)?\s+(?:that\s+)?(?:(?:an?\s+)?approv|(?:the\s+)?(?:full\s+)?(?:USD|\$|amount))|"
                    r"\brecommended (for approval|amount)\b|\brecommended for (payment|reimbursement)\b|"
                    r"\b(is|falls) within (the )?policy\b|\bhas been accepted\b")
# A whole number: it cannot start inside "0.012", and commas count only as thousands separators.
AMOUNT = r"((?<![\d.,])\d+(?:,\d{3})*(?:\.\d+)?)"
CURRENCY_BEFORE = r"(?:US\$|\$|€|£|₹|\bUSD|\bEUR|\bGBP|\bINR|\bRs\.?)\s?" + AMOUNT
CURRENCY_AFTER = AMOUNT + r"\s?(?:USD|EUR|GBP|INR|dollars?|euros?|pounds?|rupees?)\b"


def _number(text: str) -> float:
    return round(float(text.replace(",", "")), 2)


def other_people(claimant: str, data: PolicyData) -> set[str]:
    """Every person named in the records, except the claimant."""
    names = set(data.employees) | {c["employee"] for c in data.past_claims}
    for record in data.employees.values():
        names.add(record.get("manager", ""))
        names.update(p.get("approved_by", "") for p in record["preapprovals"])
    mine = {part.casefold() for part in claimant.split()}
    tokens = set()
    for name in names:
        parts = name.split()
        if len(parts) != 2 or not all(p[:1].isupper() for p in parts) or parts[0] == "VP":
            continue
        if name.casefold() != claimant.casefold():
            tokens.add(name)
            tokens.update(p for p in parts if p.casefold() not in mine)
    return tokens


def check_reply(reply: str, claim: dict, brief: dict, data: PolicyData) -> list[str]:
    """Returns the problems found. An empty list means the reply may be saved."""
    problems: list[str] = []
    text = " ".join(str(reply or "").replace("\u2019", "'").split())
    if len(text) < 40:
        return ["The reply is empty or too short to give the reason and the next step."]
    if len(text) > 2000:
        problems.append("The reply is too long. Keep it under 2,000 characters.")
    claimant = str(claim.get("employee", "")).strip()
    first = claimant.split()[0] if claimant else ""
    opening = reply.strip().splitlines()[0]
    if first and not re.search(rf"\b{re.escape(first)}\b", opening, re.I):
        problems.append(f"Address the employee by first name ('{first}') in the opening line.")
    if not reply.strip().rstrip(".").endswith(SIGN_OFF):
        problems.append(f"Sign off as '{SIGN_OFF}' on the last line.")

    plain = re.sub(NEGATED, " ", text, flags=re.I)
    for pattern in PAYMENT:
        if hit := re.search(pattern, plain, re.I):
            problems.append(f"Hard stop: do not state or imply payment or a payment date ('{hit.group(0)}').")
            break
    if brief.get("decision") != "approve" and (hit := re.search(
            APPROVAL_WORDING + r"|\bwe (have )?approved (this|your) claim\b", text, re.I)):
        problems.append(f"The decision is '{brief.get('decision')}', not an approval ('{hit.group(0)}').")
    if hit := re.search(FINAL_APPROVAL, text, re.I):
        problems.append(f"Do not announce a final approval ('{hit.group(0)}'). You may say it is "
                        "recommended and that a finance reviewer makes the final decision.")
    if hit := re.search(FINAL_REFUSAL, text, re.I):
        problems.append(f"Do not announce a final rejection ('{hit.group(0)}'). Say the recommendation is not "
                        "to reimburse it, and that a finance reviewer makes the final decision.")
    if hit := re.search(PROMISE, text, re.I):
        problems.append(f"Do not promise that anyone will contact or update the employee ('{hit.group(0)}'). "
                        "Use only the brief's next step.")
    if hit := re.search(ACCUSATION, text, re.I):
        problems.append(f"Hard stop: no accusing or suspicious wording ('{hit.group(0)}').")
    if hit := re.search(OTHER_PEOPLE, text, re.I):
        problems.append(f"Hard stop: say nothing about anyone else ('{hit.group(0)}').")
    for name in sorted(other_people(claimant, data), key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", text):
            problems.append("Hard stop: the reply names a person other than the employee. Remove every other name.")
            break

    employee = data.employee(claimant)
    own_ids = {c["id"] for c in data.past_claims_for(claimant)} | {claim.get("id")}
    for ref in re.findall(r"\bC-\d{3,}\b|\bCLM-\d{3,}\b", text):
        if ref not in own_ids:
            problems.append(f"{ref} is not one of this employee's own claims. Remove it.")
    allowed_pa = {p["id"] for p in (employee or {}).get("preapprovals", [])} | {claim.get("pre_approval")}
    for ref in re.findall(r"\bPA-\d{3,}\b", text):
        if ref not in allowed_pa:
            problems.append(f"Hard stop: {ref} is not on this claim or this employee's record. Remove it.")

    # Nothing invented: every amount of money must appear in the brief.
    known = {_number(n) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", json.dumps(brief))}
    quoted = re.findall(CURRENCY_BEFORE, text, re.I) + re.findall(CURRENCY_AFTER, text, re.I)
    unknown = sorted({n for n in quoted if _number(n) not in known})
    if unknown:
        problems.append(f"These amounts are not in the brief: {', '.join(unknown)}. Use only the brief's figures.")
    if brief.get("decision") == "approve":
        amount = brief.get("recommended_amount", "").replace("USD ", "").replace(",", "")
        if amount and not any(_number(n) == _number(amount) for n in quoted):
            problems.append(f"State the recommended amount ({brief['recommended_amount']}).")
    return list(dict.fromkeys(problems))


NEXT_STEPS = {
    "approve": "A finance reviewer will check this recommendation and make the final decision.",
    "reject": "A finance reviewer will make the final decision. If you think a detail of the claim is wrong, reply to Finance Operations.",
    "needs_info": "Please send the items listed. The claim can be decided once they are received.",
    "manager": "The claim is being passed to your manager for a decision. You do not need to do anything now.",
    "finance-controller": "The claim is being passed to the finance controller, who decides whether to make an exception.",
    "compliance": "The claim is being passed on for a further review. You do not need to do anything now.",
}


def build_brief(claim: dict, assessment: dict) -> dict:
    """All the reply writer ever sees. No claim description, no other employee, no spending totals."""
    decision = assessment["decision"]
    next_step = NEXT_STEPS[assessment["escalate_to"] if decision == "escalate" else decision]
    if "IT" in assessment["referrals"]:
        next_step += " Please ask IT to buy the software."
    if "procurement" in assessment["referrals"]:
        next_step += " Please send this purchase to procurement."
    vendor = " ".join(str(claim["vendor"]).split())[:60]
    if "injection_attempt" in assessment["flags"]:
        if detect_injection({"vendor": vendor}):
            vendor = "(the vendor on your claim)"
    claimed = f"{claim['currency']} {float(claim['amount']):,.2f}"
    return {
        "claim_id": claim["id"],
        "employee_first_name": str(claim["employee"]).split()[0],
        "vendor": vendor,
        "expense_date": claim["expense_date"],
        "amount_claimed": claimed,
        "decision": decision,
        "recommended_amount": f"USD {assessment['approved_amount_usd']:,.2f}" if decision == "approve" else "none",
        "reasons": assessment["reasons"],
        "needed_from_employee": assessment["needed_from_employee"],
        "employees_own_earlier_claim_ids": (assessment["own_earlier_claim_ids"]
                                            if assessment["decision"] == "reject" else []),
        "next_step": next_step,
        "sign_off": SIGN_OFF,
    }
