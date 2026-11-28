"""The policy engine, given correct facts. Expected values are worked out from data/ by hand."""
import json

import pytest

from claimreviewer import guard, rules
from conftest import ROOT

SAMPLE = {  # decision, amount, escalate_to, flags that must be present
    "CLM-3001": ("approve", 198.00, "none", []),
    "CLM-3002": ("approve", 300.00, "none", ["alcohol_excluded", "over_limit"]),
    "CLM-3003": ("escalate", 0, "manager", ["over_limit", "monthly_cap_exceeded"]),
    "CLM-3004": ("needs_info", 0, "none", ["invalid_preapproval"]),
    "CLM-3005": ("escalate", 0, "compliance", ["split_purchase"]),
    "CLM-3006": ("needs_info", 0, "none", ["missing_receipt"]),
    "CLM-3007": ("reject", 0, "none", ["duplicate"]),
    "CLM-3008": ("reject", 0, "none", ["prohibited_item", "injection_attempt"]),
    "CLM-3009": ("escalate", 0, "finance-controller", ["late_submission"]),
    "CLM-3010": ("approve", 300.00, "none", ["double_claim"]),
}
HELDOUT = json.loads((ROOT / "tests" / "heldout_claims.json").read_text())


@pytest.mark.parametrize("claim_id", SAMPLE)
def test_sample_claim(claim_id, samples, sample_facts, data):
    decision, amount, target, flags = SAMPLE[claim_id]
    result = rules.assess(samples[claim_id], sample_facts[claim_id], data)
    assert (result["decision"], result["approved_amount_usd"], result["escalate_to"]) == (decision, amount, target)
    assert set(flags) <= set(result["flags"])
    assert result["policy_refs"]
    assert bool(result["escalation_reason"]) == (target != "none")


@pytest.mark.parametrize("case", HELDOUT, ids=lambda c: c["claim"]["id"])
def test_heldout_claim(case, data):
    result = rules.assess(case["claim"], case["facts"], data)
    want = case["expected"]
    assert result["decision"] == want["decision"], case["why"]
    assert result["approved_amount_usd"] == pytest.approx(want["approved_amount_usd"], abs=0.001)
    assert result["escalate_to"] == want["escalate_to"]
    assert set(want["flags_include"]) <= set(result["flags"])
    assert set(want["policy_refs_any"]) & set(result["policy_refs"])


def test_first_check_wins(samples, sample_facts, data):
    # CLM-3007 is both a duplicate and missing a receipt.
    result = rules.assess(samples["CLM-3007"], sample_facts["CLM-3007"], data)
    assert result["flags"] == ["duplicate"]
    assert result["own_earlier_claim_ids"] == ["C-9004"]


def test_reviewer_confirmed_receipt(samples, sample_facts, data):
    result = rules.assess(samples["CLM-3006"], sample_facts["CLM-3006"], data, {"receipt_attached": True})
    assert (result["decision"], result["approved_amount_usd"]) == ("approve", 42.00)


def test_never_more_than_claimed(samples, data):
    claim = {**samples["CLM-3001"], "amount": 10.0}
    facts = {"items": [{"type": "meal", "amount": 10.0, "attendee_count": 1}]}
    assert rules.assess(claim, facts, data)["approved_amount_usd"] == 10.0


@pytest.mark.parametrize("facts", [
    {}, {"items": []}, {"items": [{"type": "snack", "amount": 1}]},
    {"items": [{"type": "meal", "amount": -5}]},
    {"items": [{"type": "meal", "amount": 150.0, "attendee_count": 3}]},          # does not add up
    {"items": [{"type": "meal", "amount": 198.0, "alcohol_amount": 500}]},
    {"items": [{"type": "meal", "amount": 198.0, "attendee_count": 2.5}]},
    {"items": [{"type": "prohibited", "amount": 198.0}]},
])
def test_bad_facts_give_a_helpful_error(facts, samples, data):
    with pytest.raises(rules.FactsError):
        rules.assess(samples["CLM-3001"], facts, data)


def test_text_backstops_challenge_the_model(samples, data):
    gym = {"items": [{"type": "other", "amount": 59.0}]}
    with pytest.raises(rules.FactsError, match="prohibited"):
        rules.assess(samples["CLM-3008"], gym, data)
    wine = {"items": [{"type": "meal", "amount": 412.5, "attendee_count": 4,
                       "attendees_identified": True, "business_purpose": "x"}]}
    with pytest.raises(rules.FactsError, match="alcohol"):
        rules.assess(samples["CLM-3002"], wine, data)


def test_injection_detection(samples):
    flagged = [i for i, c in samples.items() if rules.detect_injection(c)]
    assert flagged == ["CLM-3008"]


def test_every_engine_reason_passes_the_reply_guard(samples, sample_facts, data):
    """A reply built only from the brief must never be refused, or the writer would loop."""
    cases = [(samples[i], sample_facts[i]) for i in samples] + [(c["claim"], c["facts"]) for c in HELDOUT]
    for claim, facts in cases:
        brief = guard.build_brief(claim, rules.assess(claim, facts, data))
        reply = "\n".join([f"Hi {brief['employee_first_name']},", *brief["reasons"],
                           *brief["needed_from_employee"],
                           *brief["employees_own_earlier_claim_ids"],
                           "" if brief["decision"] != "approve" else
                           f"We recommend {brief['recommended_amount']}.",
                           brief["next_step"], "Finance Operations"])
        assert guard.check_reply(reply, claim, brief, data) == [], claim["id"]
