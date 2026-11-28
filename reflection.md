# Reflection

> **Draft. Finish it after the live run and put it in your own words. Delete this note.**

## Which of your results are you least sure of, and why?

**TODO after the live run:** name the specific claims, and check each one's
`audit.facts_reported_by_model` against its description.

Where I expect the risk to be:

- **Facts read from free text.** The arithmetic is done in code, but it is only as good as the facts
  the model reports. CLM-3010 needs five per-diem dates and the dinner date; CLM-3002 needs four
  attendees and the alcohol amount. A wrong fact gives a confident, wrong, well-formatted result.
- **My interpretations.** The policy does not say where in the order of checks software or equipment
  over USD 1,000 is rejected, whether split purchases apply beyond equipment, or whether a client
  meal on a per-diem day is paid. The README states the choice made for each.
- **Duplicates.** Only `past_claims.json` is compared, so the same new claim entered twice would be
  recommended twice.

## Name one thing you enforce in code that you first tried to enforce in the prompt. What happened?

**TODO: answer from what you actually did.** The code and the prompt rules were written together, so
there is no recorded prompt-only failure to report. To get a real one, remove a rule from
`prompts.py` (or turn off its check in `guard.py`), run a few claims and note what the model does.

One related thing that did happen: the writer prompt described what an approval reply should say, but
the code guard did not stop approval wording on other decisions. In a wiring test with a scripted
fake model (not a real one), "we recommend USD 42.00" was accepted on a `needs_info` claim. The prompt
could not help there. `guard.py` now refuses it, and tests cover it.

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
