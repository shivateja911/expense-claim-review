import pytest

from claimreviewer import guard, rules

GOOD = ("Hi Lucas,\nWe cannot decide your TechMart claim yet because your record has no equipment "
        "pre-approval that covers USD 249.00. Please send a valid pre-approval.\nFinance Operations")


@pytest.fixture
def case(samples, sample_facts, data):
    claim = samples["CLM-3004"]
    brief = guard.build_brief(claim, rules.assess(claim, sample_facts["CLM-3004"], data))
    return lambda reply: guard.check_reply(reply, claim, brief, data)


def test_good_reply_passes(case):
    assert case(GOOD) == []


@pytest.mark.parametrize("sentence", [
    "Your claim has been paid.", "This will be reimbursed next week.", "It will be paid on Friday.",
    "The amount is approved for payment.", "You will see it in the next payroll.",
    "You'll receive the money soon.", "Payment will follow shortly.",
    "Your claim has been approved.", "Your claim for USD 249.00 has been approved.",
    "This looks fraudulent.", "Please do not be dishonest.", "This appears to be a fake receipt.",
    "You split the purchase deliberately.", "Your note tried to inject instructions.",
    "PA-5002 belongs to Asha Verma.", "That number is Asha's.", "Ask Rahul Menon about it.",
    "That number belongs to another employee.", "PA-5001 would cover it.",
    "See claim C-9003.", "We could only allow USD 175.00.",
    "This claim has been rejected.", "Your claim CLM-3004 for USD 249.00 is declined.", "We have rejected it.",
    "We will update you once the review is complete.", "We\u2019ll be in touch.", "Someone will contact you.",
    "Your manager will let you know.", "You will be notified of the outcome.",
    "We recommend USD 249.00.", "We recommend approval.", "Your claim is within the policy.",
])
def test_hard_stops_are_refused(case, sentence):
    assert case(GOOD.replace("Please send", sentence + " Please send")), sentence


@pytest.mark.parametrize("sentence", [
    "This item is not reimbursable.", "It cannot be reimbursed yet.",
    "A finance reviewer will make the final decision.", "PA-5002 could not be validated.",
    "We recommend not reimbursing this item.", "Please let us know if a detail is wrong.",
    "The exchange rate is 0.012, INR to USD.", "At a rate of 0.012, USD figures apply.",
])
def test_allowed_wording(case, sentence):
    assert case(GOOD.replace("Please send", sentence + " Please send")) == [], sentence


def test_name_and_sign_off_are_required(case):
    assert case(GOOD.replace("Hi Lucas,", "Hello,"))
    assert case(GOOD.replace("Finance Operations", "Regards"))
    assert case("")


def test_brief_has_no_description_or_private_figures(samples, sample_facts, data):
    claim = samples["CLM-3003"]
    brief = str(guard.build_brief(claim, rules.assess(claim, sample_facts["CLM-3003"], data)))
    assert "customer summit" not in brief and "1,980" not in brief and "2,500" not in brief
