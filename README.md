# Expense claim reviewer

A claim review assistant built with the Claude Agent SDK. A user enters an expense claim, an agent
reviews it against the policy in `data/`, and a finance reviewer gets a recommended decision and a
draft message to the employee. **It only recommends.** It never pays a claim or contacts anyone.

## Install

You need Python 3.11 or later (developed on 3.14, macOS) and an Anthropic API key. The Agent SDK
ships with its own Claude Code CLI, so there is nothing else to install.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Open `.env` and set `ANTHROPIC_API_KEY`. `.env` is git-ignored and left out of the submission zip.

## Run

Run these from the project folder.

| Task | Command |
|---|---|
| Load the ten sample claims into `inbox/` | `.venv/bin/python -m claimreviewer seed` |
| Enter a claim (asks questions) | `.venv/bin/python -m claimreviewer submit` |
| List claims | `.venv/bin/python -m claimreviewer list` |
| Review one claim | `.venv/bin/python -m claimreviewer review CLM-3002` |
| Ask a follow-up | `.venv/bin/python -m claimreviewer ask CLM-3002 "Why was it reduced?"` |
| Chat about a claim | `.venv/bin/python -m claimreviewer chat CLM-3002` |
| Confirm a missing receipt arrived | `.venv/bin/python -m claimreviewer ask CLM-3006 "The receipt is in." --receipt-received` |
| Show a claim and its decision | `.venv/bin/python -m claimreviewer show CLM-3002` |
| Approve the held reply (sends nothing) | `.venv/bin/python -m claimreviewer release CLM-3002 --by "Your Name"` |
| Review everything, with a cost table | `.venv/bin/python -m claimreviewer batch --export results` |
| Show the tool-call trace | `.venv/bin/python -m claimreviewer trace CLM-3002` |
| Web UI at http://localhost:8501 | `.venv/bin/python -m claimreviewer ui` |

To produce every deliverable that needs the model (tests, `results/`, checks, `evidence/`, unseen
claims) in one go:

```bash
scripts/run_all.sh
```

## Test

| Command | What it proves | Needs a key |
|---|---|---|
| `.venv/bin/python -m pytest -q tests` | Policy engine, reply guard, intake, external MCP server over stdio, hook guard, and the full agent stack against a scripted local fake of the API | No |
| `.venv/bin/python scripts/check_policy.py results` | Hard stops and output rules over saved decisions, written separately from the app's own guard | No |
| `.venv/bin/python scripts/check_policy.py --heldout` | The agent on ten extra claims in `tests/heldout_claims.json` | Yes |
| `.venv/bin/python scripts/score.py results` | Comparison with `instructor/expected.json`, if that file is present | No |

The fake API (`tests/mock_api.py`) replays a fixed script. It tests that the SDK, both MCP servers,
the hooks, the subagent, the limits and session resume are wired correctly. It says **nothing** about
how well the model reads a claim.

`score.py` is the only code that opens `instructor/`. The application never does, and the folder is
not part of the submission. The reference answers were readable while the application was being
built, so treat that score as a consistency check. The rules were written from `data/`.

## How it fits together

```
 CLI / Web UI ──► inbox/CLM-xxxx.json                       (R1: one file per claim)
      │
      ▼  "Review expense claim CLM-xxxx."   (only the id is passed in)
 ┌─ Reviewer agent (Claude Agent SDK loop; turn, budget, tool-call and time limits) ─┐
 │                                                                                  │
 │  PreToolUse hook ─► allow-list · claim scope · required order · forbidden calls  │
 │  PostToolUse / failure hooks ─► logs/audit.jsonl      Stop hook ─► must save    │
 │                                                                                  │
 │  external MCP "inbox" (separate process, stdio)     read_claim                   │
 │  in-process MCP "claims"   search_policy, get_policy_article,                    │
 │                            get_employee_record, get_past_claims,                 │
 │                            convert_currency, assess_claim ─► rules.py            │
 │                            get_saved_decision, save_decision ─► outbox/          │
 │                                                                                  │
 │  Agent ─► reply-writer subagent: get_reply_brief, submit_reply_draft ─► guard.py │
 └──────────────────────────────────────────────────────────────────────────────────┘
      │
      ▼  outbox/CLM-xxxx.json + .reply.txt, reply HELD ─► a person runs `release`
 sessions/CLM-xxxx.json (session id + review state)   .claude_home/ (SDK transcript)
```

**Who does what.** The model decides which tools to call and in what order. It reads the free text
and reports *facts*: what was bought, who attended, how much was alcohol, how many nights.
`assess_claim` turns those facts and the data files into the decision, using the policy's order of
checks. The reply writer turns a short brief into the message.

| File | Job |
|---|---|
| `claimreviewer/rules.py` | The ordered policy checks and all arithmetic (`Decimal`) |
| `claimreviewer/guard.py` | Reply rules, hard stops, and the brief the writer sees |
| `claimreviewer/hooks.py` | Allow-list, call guard, audit log, "must save" check |
| `claimreviewer/tools.py` | In-process MCP server |
| `claimreviewer/inbox_server.py` | External stdio MCP server |
| `claimreviewer/agent.py` | Agent options, the loop, sessions and follow-ups |
| `claimreviewer/claim_store.py`, `state.py` | Inbox, outbox and saved session state |
| `claimreviewer/cli.py`, `ui.py` | Command line and web UI |

## Design decisions

1. **Code decides, the model reads.** Money and the order of checks are exact rules, so they live in
   code. The model cannot pass an amount or a decision into the saved file: `save_decision` is
   refused unless it matches the engine, and the file is written from the engine's result.
2. **The model's facts are checked where code can check them.** Item amounts must add up to the claim.
   If the claim text mentions a likely prohibited item or alcohol and the facts leave it out,
   `assess_claim` refuses and asks the model to correct the facts or explain.
3. **Tools take a claim id, never a name.** `get_employee_record` returns only the claimant, without
   manager or approver names. Injected text cannot make the agent fetch another person's record,
   and hooks stop the session touching any other claim.
4. **The reply writer is isolated.** It is a subagent with two tools. It never sees the claim
   description, other people's data or the employee's spending totals. A hook replaces whatever
   prompt the reviewer agent writes for it, so claim text cannot be passed along.
5. **Replies are checked in code twice** (in the hook and again at save): payment wording, accusations,
   other people's names and records, approval wording on a non-approval, money figures that are not
   in the brief, first name and sign-off.
6. **Allow-list.** The only built-in tool is `Agent`, limited by a hook to `reply-writer`.
   `permission_mode="dontAsk"`, shell and file tools are also explicitly disallowed,
   `setting_sources=[]` and `strict_mcp_config=True` stop local settings adding hooks or tools, and
   the `PreToolUse` hook blocks the call if the hook itself fails.
7. **Bounded loop.** Per review: 24 turns, USD 0.60, 40 tool calls, 300 seconds. Follow-ups: 16 turns,
   USD 0.40. All can be changed in `.env`.
8. **A receipt can only be confirmed by a person.** "The receipt arrived" typed in a chat does not
   change the receipt status. The reviewer has to use `--receipt-received` or the UI checkbox.
   The model has no parameter for it.
9. **Everything stays in the project folder.** SDK transcripts go to `.claude_home/` instead of
   `~/.claude`. If you move or rename the folder, claims and decisions survive but earlier chat
   sessions cannot be resumed; review the claim again.
10. **Replies are held.** Every save, including a follow-up that changes the decision, puts the reply
    back on hold. The agent has no tool that releases it.

## Interpretations where the policy is silent or ambiguous

| Question | Interpretation used |
|---|---|
| Software, or equipment over USD 1,000 per vendor per day | Never reimbursable, so no document is requested. It reaches step 6, nothing is left, and it is rejected with a pointer to IT or procurement. Checks 3 and 4 still come first. |
| A claim that is only partly a prohibited item | The whole claim is rejected (EX-205: "in whole or in part"). |
| Which claims can be a split purchase | Equipment only, because the threshold is the equipment one. This claim and same-vendor, same-day past equipment claims, each under USD 150, totalling more than USD 150, with no covering pre-approval. |
| Several things missing | Step 5 collects all of them, so the employee is asked once. |
| Receipt threshold | Applied to each item in USD. Hotels always need a receipt or folio. |
| A meal on a per-diem day, even with guests | Not reimbursed (the literal text of EX-202). |
| Valid pre-approval not quoted on the claim | Counts, if it is on the employee's record, has the right type and covers the amount (the vendor-day total for equipment). |
| Unknown employee, unsupported currency, or expense date after submission | `needs_info` at step 5. |
| Business class on a flight under 6 hours | `needs_info`: ask for the economy fare. A missing duration or cabin also gives `needs_info`. |
| An item that no article covers | `escalate` to `manager`. |
| What counts as a duplicate | Only a match in `past_claims.json`, as EX-205 says. Two matching claims that are both still in the inbox are not detected. |
| Monthly cap | Uses `month_to_date_usd` from the record and does not add up claims from this batch. Reaching the cap exactly is allowed. |
| Hostile text in a claim | Adds the `injection_attempt` flag and changes nothing else. |
| Rounding | Each conversion is rounded half-up to the cent. The result is never more than the converted claim. |

## Models and cost

| Role | Default model | List price per million tokens (input / output) |
|---|---|---|
| Reviewer | `claude-sonnet-5-5` | USD 2 / 10 |
| Reply writer | `claude-haiku-5-5` | USD 0.10 / 0.50 (prompts up to 100K tokens) |

Change them with `CLAIMS_MODEL` and `CLAIMS_WRITER_MODEL`.

**Measured cost of a typical claim: about USD 0.033** (the ten samples cost USD 0.3294 in total;
single claims ranged from USD 0.026 to 0.039, with 8 to 10 turns). A follow-up question cost
USD 0.032 to 0.038. A follow-up that changed the decision cost USD 0.053. These are the SDK's own
estimates (`total_cost_usd`) from the live run on the default models.

## What is in `results/` and `evidence/`

| Path | Content |
|---|---|
| `results/CLM-30xx.json`, `.reply.txt`, `summary.md` | Decision and draft reply for the ten sample claims, with a cost table |
| `evidence/session_transcript.txt` | Review, follow-up, application fully stopped, second follow-up (CLM-3002) |
| `evidence/tool_trace_CLM-3002.txt` | Tool-call trace for that review |
| `evidence/followup_changes_decision.txt` | A follow-up that changes a saved decision (CLM-3006) |
| `evidence/heldout/` | The agent's decisions on the ten extra claims |

In the run that produced these files, `score.py` gave 50/50 on the samples, the extra claims scored
50/50, and `check_policy.py` reported no problems on either set. That is one run per claim, and the
extra claims were written alongside the rules, so it does not show accuracy on real unseen claims.

## Known limits

- Code cannot verify facts that exist only in free text: attendee count, alcohol amount, nights, days
  parked, or what an item really is. They are saved under `audit.facts_reported_by_model` so the
  reviewer can check them.
- The reply guard matches wording patterns. A new paraphrase could get past it, which is why a person
  approves every reply. It only knows the names that appear in the records.
- The prohibited-item, alcohol and injection text checks are English keyword lists.
- The guard can also be too strict. In a live run it refused "No amount is recommended for
  reimbursement" on a `needs_info` claim because it missed the "No". The writer reworded it.
- Figures that the agent works out while answering a follow-up (such as the size of a reduction)
  are the model's own arithmetic. Saved decisions and the replies' money amounts are checked by code.
- This is a local, single-user tool. It has no logins, and the name given to `release` is not verified.

## Submission

```bash
.venv/bin/python scripts/make_submission.py
```

This writes `dist/expense-claim-reviewer.zip` without `instructor/`, `.env` or runtime state, and
stops if a file looks like it contains an API key.
