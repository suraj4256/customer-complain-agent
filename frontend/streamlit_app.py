import json
import os
from pathlib import Path

import httpx
import streamlit as st
from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parents[1] / ".env")

API_URL = os.getenv("API_URL", "http://localhost:8000")
CUSTOMERS_FILE = Path(__file__).resolve().parents[1] / "data" / "customers.json"

STATUS_LABELS = {
    "diagnosed": ("Diagnosed", st.success),
    "fix_recommended": ("Fix recommended", st.success),
    "clarification_required": ("More information needed", st.warning),
    "escalated": ("Escalated", st.warning),
    "abstained": ("No reliable diagnosis", st.error),
}

EXAMPLES = {
    "": ("", None),
    "UK gift card checkout": (
        "Checkout fails whenever we combine a gift card with a discount code.",
        "ACCT-006",
    ),
    "Missing dashboard orders": (
        "Several orders have disappeared from our dashboard after changing the date filter.",
        "ACCT-003",
    ),
    "Wholesale tax exemption": (
        "Our wholesale account is being charged tax even though we should be tax exempt.",
        "ACCT-005",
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


def show_citations(title, citations):
    if not citations:
        return
    st.markdown(f"**{title}**")
    for item in citations:
        st.markdown(f"- `{item['source_id']}`: {item.get('reason', '')}")


def show_result(result):
    diagnosis = result["diagnosis"]
    label, banner = STATUS_LABELS.get(result["status"], (result["status"], st.info))
    banner(f"{label} · confidence: {diagnosis.get('confidence', 'none')}")

    if diagnosis.get("likely_cause"):
        st.subheader("Likely cause")
        st.write(diagnosis["likely_cause"])

    if diagnosis.get("recommended_action"):
        st.subheader("Recommended action")
        st.write(diagnosis["recommended_action"])

    if diagnosis.get("clarifying_questions"):
        st.subheader("Questions for the customer")
        for question in diagnosis["clarifying_questions"]:
            st.markdown(f"- {question}")

    show_citations("Supporting evidence", diagnosis.get("supporting_evidence"))
    show_citations("Contradictory evidence", diagnosis.get("contradictory_evidence"))

    if diagnosis.get("rationale"):
        st.caption(diagnosis["rationale"])

    with st.expander("Investigation trace"):
        for number, step in enumerate(result.get("trace", []), start=1):
            outcome = step.get("outcome", "")
            detail = step.get("reason") or step.get("details") or step.get("error") or ""
            if "result_count" in step:
                detail = f"{step['result_count']} result(s)"
            st.markdown(f"{number}. **{step.get('step')}** ({outcome}) {detail}")

    if result.get("customer_context"):
        with st.expander("Customer context"):
            st.json(result["customer_context"])

    if result.get("error"):
        st.caption(f"Error: {result['error']}")


st.set_page_config(page_title="Northstar Complaint Investigator", layout="centered")
st.title("Northstar Complaint Investigator")
st.caption(
    "Finds the likely root cause of a customer complaint from support "
    "history, known defects and product documentation."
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
    complaint = st.text_area("Complaint", value=example_complaint, height=120)
    account = st.selectbox("Account", account_options, index=default_index)
    submitted = st.form_submit_button("Investigate")

if submitted:
    if len(complaint.strip()) < 10:
        st.error("Please describe the complaint in at least 10 characters.")
    else:
        payload = {
            "complaint": complaint,
            "account_id": None if account == "(none)" else account,
        }
        with st.spinner("Investigating, this usually takes 20-60 seconds..."):
            try:
                response = httpx.post(f"{API_URL}/investigate", json=payload, timeout=180)
                response.raise_for_status()
            except httpx.ConnectError:
                st.error(
                    f"Can't reach the API at {API_URL}. "
                    "Start it with `uvicorn app.main:app --reload`."
                )
            except httpx.HTTPStatusError as exc:
                st.error(f"The API returned {exc.response.status_code}: {exc.response.text}")
            except httpx.TimeoutException:
                st.error("The investigation timed out. Try again.")
            else:
                show_result(response.json())
