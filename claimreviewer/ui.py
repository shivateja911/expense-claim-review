"""Web UI. Start with:  python -m claimreviewer ui"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import streamlit as st

from claimreviewer import agent, config, view
from claimreviewer.claim_store import (CATEGORIES, ClaimError, list_claim_ids, load_claim,
                                       save_new_claim, seed_sample_claims)
from claimreviewer.state import RELEASED_STATUS, load_decision, load_state, release_reply

st.set_page_config(page_title="Expense claim reviewer", layout="wide")
config.ensure_dirs()


def literal(text: str) -> None:
    """Claim text and model text are shown as plain text, never as markdown or HTML."""
    st.code(text, language=None, wrap_lines=True)


def run_with_progress(label: str, call):
    with st.status(label, expanded=True) as status:
        def on_event(event):
            line = view.event_line(event)
            if line:
                st.text(line)

        try:
            result = call(on_event)
        except (ClaimError, agent.AgentError) as exc:
            status.update(label=str(exc), state="error")
            return None
        status.update(label=result.error or f"Done. Cost USD {result.cost_usd:.4f}",
                      state="error" if result.error else "complete", expanded=bool(result.error))
    return result


st.title("Expense claim reviewer")
st.caption("The assistant only recommends. A finance reviewer makes the final decision and pays. "
           "Nothing is sent to employees.")
if not config.has_credentials():
    st.warning("No API credentials found. Add ANTHROPIC_API_KEY to .env, then restart. "
               "You can still enter claims and read saved decisions.")

if flash := st.session_state.pop("flash", None):
    st.success(flash)

claim_tab, new_tab, batch_tab = st.tabs(["Review a claim", "New claim", "Batch and summary"])

with new_tab:
    with st.form("intake", clear_on_submit=False):
        left, right = st.columns(2)
        employee = left.text_input("Employee name")
        expense_date = right.date_input("Expense date", value=date.today(), format="YYYY-MM-DD")
        category = left.selectbox("Category", CATEGORIES)
        vendor = right.text_input("Vendor")
        amount = left.text_input("Amount")
        currency = right.text_input("Currency", value="USD", max_chars=3)
        receipt = left.radio("Receipt", ["attached", "missing"], horizontal=True)
        pre_approval = right.text_input("Pre-approval number (optional)")
        description = st.text_area("Description", max_chars=4000)
        submitted = st.form_submit_button("Save claim")
    if submitted:
        try:
            claim = save_new_claim(config.INBOX, {
                "employee": employee, "expense_date": expense_date.isoformat(), "category": category,
                "vendor": vendor, "amount": amount, "currency": currency, "receipt": receipt,
                "pre_approval": pre_approval, "description": description})
        except ClaimError as exc:
            st.error(str(exc))
        else:
            st.session_state["selected"] = claim["id"]
            st.session_state["flash"] = f"Saved {claim['id']} to inbox/{claim['id']}.json. Review it on the first tab."
            st.rerun()

with claim_tab:
    ids = list_claim_ids(config.INBOX)
    if not ids:
        st.info("The inbox is empty.")
        if st.button("Load the ten sample claims"):
            seed_sample_claims(config.INBOX, config.DATA_DIR / "claims.json")
            st.rerun()
    else:
        selected = st.session_state.get("selected")
        claim_id = st.selectbox("Claim", ids, index=ids.index(selected) if selected in ids else 0)
        st.session_state["selected"] = claim_id
        try:
            claim = load_claim(config.INBOX, claim_id)
        except ClaimError as exc:
            st.error(str(exc))
            st.stop()
        record = load_decision(config.OUTBOX, claim_id)
        left, right = st.columns([2, 3])
        with left:
            st.subheader("What the employee submitted")
            literal("\n".join(f"{k}: {v}" for k, v in claim.items()))
            if st.button("Review again (new session)" if record else "Review claim", type="primary"):
                result = run_with_progress(f"Reviewing {claim_id}",
                                           lambda cb: agent.review_claim(claim_id, cb))
                if result and not result.error:
                    st.rerun()
        with right:
            if not record:
                st.info("Not reviewed yet.")
            else:
                st.subheader("Recommended decision")
                a, b, c = st.columns(3)
                a.caption("Decision")
                a.markdown(f"## {record['decision'].replace('_', ' ')}")
                b.metric("Approved (USD)", f"{record['approved_amount_usd']:,.2f}")
                c.metric("Escalate to", record["escalate_to"])
                st.text(f"Policy: {', '.join(record['policy_refs']) or '-'}")
                st.text(f"Flags: {', '.join(record['flags']) or '-'}")
                if record["escalation_reason"]:
                    st.text(f"Escalation reason: {record['escalation_reason']}")
                st.markdown("**Draft reply to the employee**")
                literal(record["reply_to_employee"])
                if record["reply_status"] == RELEASED_STATUS:
                    st.success(f"Reply approved. See outbox/released/{claim_id}.txt. Nothing was sent.")
                else:
                    st.warning("Reply is held until a person approves it.")
                    approver = st.text_input("Your name", key=f"approver-{claim_id}")
                    if st.button("Approve reply", disabled=not approver.strip()):
                        release_reply(config.OUTBOX, claim_id, approver)
                        st.rerun()
                with st.expander("Policy checks, in order"):
                    st.dataframe(record["audit"]["checks"], hide_index=True)
                with st.expander("Full saved decision (JSON)"):
                    st.json(record, expanded=False)
        with st.expander("Tool-call trace (audit log)"):
            lines = [view.event_line(e) for e in view.read_trace(claim_id)]
            literal("\n".join(line for line in lines if line) or "No tool calls yet.")

        state = load_state(config.SESSIONS, claim_id)
        if record and state and state.session_id:
            st.divider()
            st.subheader("Follow-up questions")
            st.caption(f"Session {state.session_id} is saved on disk and survives a restart.")
            for turn in state.turns:
                if turn.get("reviewer"):
                    with st.chat_message("user"):
                        st.text(turn["reviewer"])
                with st.chat_message("assistant"):
                    st.text(turn.get("assistant") or turn.get("error") or "")
            receipt_received = False
            if claim.get("receipt") == "missing" and not state.receipt_confirmed_by_reviewer:
                receipt_received = st.checkbox("I confirm the missing receipt has now been received",
                                               key=f"receipt-{claim_id}")
            if question := st.chat_input(f"Ask about {claim_id}"):
                result = run_with_progress("Thinking", lambda cb: agent.follow_up(
                    claim_id, question, cb, receipt_received))
                if result and not result.error:
                    st.rerun()

with batch_tab:
    ids = list_claim_ids(config.INBOX)
    pending = [i for i in ids if not load_decision(config.OUTBOX, i)]
    st.write(f"{len(ids)} claim(s) in the inbox, {len(pending)} not reviewed.")
    everything = st.checkbox("Also re-review claims that already have a decision")
    targets = ids if everything else pending
    if st.button(f"Review {len(targets)} claim(s)", disabled=not targets):
        rows, total = [], 0.0
        progress = st.progress(0.0)
        for number, claim_id in enumerate(targets, 1):
            result = run_with_progress(f"Reviewing {claim_id}",
                                       lambda cb, c=claim_id: agent.review_claim(c, cb))
            if result:
                total += result.cost_usd
                rows.append(view.summary_row(claim_id, result.decision if result.decision_changed else None,
                                             vars(result)))
            progress.progress(number / len(targets))
        st.dataframe(rows, hide_index=True)
        st.write(f"Cost of this batch: USD {total:.4f}")
    st.subheader("Saved decisions")
    saved = []
    for claim_id in ids:
        if record := load_decision(config.OUTBOX, claim_id):
            state = load_state(config.SESSIONS, claim_id)
            saved.append({"claim": claim_id, "decision": record["decision"],
                          "approved_usd": record["approved_amount_usd"], "escalate_to": record["escalate_to"],
                          "flags": ", ".join(record["flags"]), "reply": record["reply_status"],
                          "cost_usd": state.total_cost_usd if state else None})
    st.dataframe(saved, hide_index=True) if saved else st.text("None yet.")
