# Reflection

> **Draft prepared with the coding assistant from the recorded runs. Check it, put it in your own words, then delete this note.**

## Which of your results are you least sure of, and why?

In the final run all ten samples matched `score.py` and passed the policy check, but each claim ran only once in it.

- **CLM-3005 (split purchase).** The decision follows EX-205, but the reply tells the employee that same-day purchases are added together, on a case going to compliance. It does not accuse anyone, yet a reviewer may prefer to say less. It also says the claim "has been passed on", which is true only once the reviewer does it.
- **CLM-3010 (per diem).** Refusing a meal on a per-diem day is the literal reading of EX-202. I apply it even to a meal with guests, where the policy is less clear.
- **Facts read from free text.** Code does the arithmetic, but on facts the model reports: per-diem dates, attendee counts, alcohol amounts. A wrong fact would give a confident, well-formatted, wrong result.
- **Follow-up explanations.** For CLM-3002 the agent worked out "$16.50 over" and "$112.50 lower" itself. Both are correct, but no code checks chat answers.
- **How far the scores go.** The ten extra claims were written alongside the rules, so they share any misreading. Two matching claims in the inbox would not be caught as duplicates.

## Name one thing you enforce in code that you first tried to enforce in the prompt. What happened?

**That a reply must not sound final or add promises.** The reviewer's prompt said the assistant only recommends, and the writer's prompt ruled out payment wording, but neither the writer's prompt nor the code ruled out announcing a rejection. In the first full live run every decision scored correctly, yet the CLM-3007 reply said the claim "has been rejected", and the CLM-3005 reply promised "we will update you". The app never contacts anyone. Both automatic scorers passed them; reading the replies found them.

I added both rules to the writer's prompt and to `guard.py`, which now refuses such drafts, and added tests. While testing, an older gap also showed up: the final-approval pattern stopped at a decimal point. In the rerun neither wording appeared. One run cannot show whether the prompt or the guard prevented it, but only the guard guarantees these patterns are refused. Patterns have a cost: the same run wrongly refused "No amount is recommended for reimbursement", and an earlier one misread the exchange rate "0.012," as an amount.

This was not a planned prompt-only experiment: most rules went into the prompt and code together.

## What would you change before letting this tell employees about their claims directly?

I would not remove the human approval yet. First I would:

1. **Measure fact extraction** on a few hundred real, labelled claims, including several runs of the
   same claim, because the saved arithmetic depends on it.
2. **Check facts against the receipt itself.** Today "receipt attached" is only a word in the claim.
3. **Generate the replies from reviewed templates** filled with the engine's reasons. A list of
   forbidden phrases cannot cover every way of promising payment or hinting at blame.
4. **Close the data gaps:** check duplicates against all claims, keep month-to-date totals current,
   and identify employees by ID instead of by a typed name.
5. **Add logins and a tamper-evident audit log,** so approval is tied to a real person.
6. **Give employees a way to challenge a result,** and sample released replies for tone and fairness.
