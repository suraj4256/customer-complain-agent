import json
import os
from pathlib import Path

import httpx
import streamlit as st
from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[1] / ".env")

API_URL = os.getenv("API_URL", "https://customer-complain-agent.onrender.com")
CUSTOMERS_FILE = Path(__file__).resolve().parents[1] / "data" / "customers.json"

STATUS_LABELS = {
    "diagnosed": ("Resolved: root cause found", st.success),
    "fix_recommended": ("Resolved: fix recommended", st.success),
    "clarification_required": ("More information needed", st.warning),
    "escalated": ("Escalated", st.warning),
    "abstained": ("Insufficient evidence", st.error),
}

SOURCE_TAGS = {
    "stated": "stated",
    "provided": "provided by you",
    "inferred": "inferred",
    "unknown": "unknown",
}

EXAMPLES = {
    "": ("", None),
    "UK gift card checkout (diagnosis)": (
        "Checkout fails whenever we combine a gift card with a discount code.",
        "ACCT-006",
    ),
    "Canadian tax (clarification)": (
        "Tax charged on my Canadian orders is incorrect.",
        "ACCT-002",
    ),
    "Missing dashboard orders": (
        "Several orders have disappeared from our dashboard after changing the date filter.",
        "ACCT-003",
    ),
    "Workaround failed (escalation)": (
        "We disabled checkout_orchestrator_v2 as the defect workaround but checkout "
        "still returns HTTP 500 for discounted carts.",
        "ACCT-001",
    ),
    "Vague complaint, no account": (
        "Checkout is broken. Please fix it immediately.",
        None,
    ),
}


@st.cache_data
def load_account_ids():
    try:
        with CUSTOMERS_FILE.open(encoding="utf-8") as file:
            return [customer["account_id"] for customer in json.load(file)]
    except (OSError, ValueError, KeyError):
        return []


def call_api(payload):
    with st.spinner("Investigating, this usually takes 20-60 seconds..."):
        try:
            response = httpx.post(f"{API_URL}/investigate", json=payload, timeout=180)
            response.raise_for_status()
            return response.json()
        except httpx.ConnectError:
            st.error(
                f"Can't reach the API at {API_URL}. "
                "Start it with `uvicorn app.main:app --reload`."
            )
        except httpx.HTTPStatusError as exc:
            st.error(f"The API returned {exc.response.status_code}: {exc.response.text}")
        except httpx.TimeoutException:
            st.error("The investigation timed out. Try again.")
    return None


def show_analysis(analysis):
    facts = analysis.get("facts") or {}
    if not facts:
        st.caption("Complaint analysis was not available for this run.")
        return

    rows = [
        {
            "Fact": field.replace("_", " "),
            "Value": item.get("value") or "-",
            "Source": SOURCE_TAGS.get(item.get("source"), item.get("source")),
        }
        for field, item in facts.items()
    ]
    st.dataframe(rows, hide_index=True, use_container_width=True)

    for answer in analysis.get("customer_answers") or []:
        st.markdown(f"- *{answer['question']}* → {answer['answer']} (stated)")


def show_citations(title, citations):
    if not citations:
        return
    st.markdown(f"**{title}**")
    for item in citations:
        st.markdown(f"- `{item['source_id']}`: {item.get('reason', '')}")


def show_trace(trace):
    rows = []
    for number, step in enumerate(trace, start=1):
        filtered = step.get("filtered_out") or []
        rows.append({
            "#": number,
            "Step": step.get("step"),
            "Outcome": step.get("outcome"),
            "Action": step.get("action", ""),
            "Source IDs": ", ".join(step.get("source_ids") or []),
            "Filtered out": "; ".join(
                f"{item['source_id']} ({item['reason']})" for item in filtered
            ),
            "ms": step.get("duration_ms"),
            "Tokens": step.get("tokens"),
            "Note": step.get("error") or step.get("reason") or step.get("details") or "",
        })
    st.dataframe(rows, hide_index=True, use_container_width=True)


def show_result(result):
    diagnosis = result["diagnosis"]
    label, banner = STATUS_LABELS.get(result["status"], (result["status"], st.info))
    banner(f"{label} · confidence: {diagnosis.get('confidence', 'none')}")

    with st.expander("Understanding of the complaint", expanded=True):
        show_analysis(result.get("analysis") or {})

    if diagnosis.get("likely_cause"):
        st.subheader("Likely cause")
        st.write(diagnosis["likely_cause"])

    if diagnosis.get("confidence_reason"):
        st.caption(f"Confidence: {diagnosis['confidence_reason']}")

    causes = diagnosis.get("possible_causes") or []
    if causes:
        st.subheader("Possible causes (ranked)")
        for rank, cause in enumerate(causes, start=1):
            supports = ", ".join(cause.get("supporting_ids") or []) or "none"
            against = ", ".join(cause.get("contradicting_ids") or []) or "none"
            st.markdown(
                f"{rank}. **{cause['cause']}** ({cause['likelihood']})  \n"
                f"Supported by: {supports} · Contradicted by: {against}"
            )

    show_citations("Supporting evidence", diagnosis.get("supporting_evidence"))
    show_citations("Contradictory evidence", diagnosis.get("contradictory_evidence"))

    if diagnosis.get("recommended_action"):
        st.subheader("Recommended action")
        st.write(diagnosis["recommended_action"])

    escalation = diagnosis.get("escalation")
    if escalation:
        st.subheader("Escalation")
        st.markdown(f"**{escalation['team']}**: {escalation.get('when') or 'now'}")
        if escalation.get("include"):
            st.markdown("Include: " + ", ".join(escalation["include"]))

    if diagnosis.get("information_needed"):
        st.subheader("Information needed next")
        for item in diagnosis["information_needed"]:
            st.markdown(f"- {item}")

    cited = {
        item["source_id"]
        for key in ("supporting_evidence", "contradictory_evidence")
        for item in diagnosis.get(key) or []
    }
    if cited:
        st.markdown("**Citations:** " + ", ".join(f"`{source}`" for source in sorted(cited)))

    if diagnosis.get("rationale"):
        st.caption(diagnosis["rationale"])

    metrics = result.get("metrics") or {}
    st.caption(
        f"Request {result.get('request_id')} · {metrics.get('duration_ms', 0) / 1000:.1f}s · "
        f"{metrics.get('llm_calls', 0)} LLM calls · "
        f"{metrics.get('input_tokens', 0) + metrics.get('output_tokens', 0)} tokens · "
        f"{metrics.get('tool_calls', 0)} tool calls"
    )

    with st.expander("Investigation trace"):
        show_trace(result.get("trace") or [])

    if result.get("customer_context"):
        with st.expander("Customer context"):
            st.json(result["customer_context"])

    if result.get("error"):
        st.caption(f"Error: {result['error']}")


def show_clarification_form(questions):
    st.subheader("Answer the questions to continue")
    with st.form("clarification_form"):
        answers = [
            (question, st.text_input(question, key=f"answer_{number}"))
            for number, question in enumerate(questions)
        ]
        if not st.form_submit_button("Continue investigation"):
            return

    filled = [
        {"question": question, "answer": answer}
        for question, answer in answers
        if answer.strip()
    ]
    if not filled:
        st.warning("Answer at least one question.")
        return

    payload = {**st.session_state.payload, "clarification_answers": filled}
    result = call_api(payload)
    if result:
        st.session_state.payload = payload
        st.session_state.result = result
        st.rerun()


st.set_page_config(page_title="Northstar Complaint Investigator", layout="wide")
st.title("Northstar Complaint Investigator")
st.caption(
    "Investigates a customer complaint using support history, known defects, "
    "product docs, release notes and account metadata."
)

example = st.selectbox("Load an example (optional)", list(EXAMPLES))
example_complaint, example_account = EXAMPLES[example]

account_options = ["(none)"] + load_account_ids()
default_index = (
    account_options.index(example_account)
    if example_account in account_options
    else 0
)

with st.form("complaint_form"):
    complaint = st.text_area("Complaint", value=example_complaint, height=110)
    account = st.selectbox("Tenant / account ID", account_options, index=default_index)

    st.markdown("Optional details (fill in what you know)")
    col1, col2, col3, col4 = st.columns(4)
    product = col1.text_input("Product", placeholder="Northstar Checkout")
    version = col2.text_input("Version", placeholder="3.8.2")
    region = col3.text_input("Region", placeholder="UK")
    environment = col4.selectbox("Environment", ["", "production", "staging"])

    with st.expander("Testing options"):
        simulate_outage = st.checkbox("Simulate retrieval outage (all searches fail)")

    submitted = st.form_submit_button("Investigate")

if submitted:
    if len(complaint.strip()) < 10:
        st.error("Please describe the complaint in at least 10 characters.")
    else:
        payload = {
            "complaint": complaint,
            "account_id": None if account == "(none)" else account,
            "product": product or None,
            "version": version or None,
            "region": region or None,
            "environment": environment or None,
            "simulate_failure": "all" if simulate_outage else None,
        }
        result = call_api(payload)
        if result:
            st.session_state.payload = payload
            st.session_state.result = result

result = st.session_state.get("result")
if result:
    st.divider()
    show_result(result)

    # One round of questions only; the follow-up always ends with an answer.
    first_round = not st.session_state.payload.get("clarification_answers")
    questions = result["diagnosis"].get("clarifying_questions") or []
    if result["status"] == "clarification_required" and questions and first_round:
        show_clarification_form(questions)
