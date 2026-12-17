"""Agent tests with a scripted LLM and fake search tools (no network)."""

import json

import pytest
from fastapi.testclient import TestClient

from app.agents import nodes
from app.agents.graph import investigate
from app.main import app


UK_DEFECT = {
    "source_id": "BUG-CHK-217",
    "title": "Checkout 500 when gift card and discount are combined in UK",
    "document_type": "known_defect",
    "score": 0.51,
}

UK_TICKET = {
    "source_id": "TICKET-1008",
    "title": "Checkout fails only for carts with gift cards",
    "document_type": "support_ticket",
    "score": 0.35,
}

ANALYSIS = {
    "symptom": {"value": "Checkout fails", "source": "stated"},
    "product_area": {"value": "Checkout", "source": "inferred"},
    "missing_facts": ["Correlation ID"],
}


class FakeMessage:
    def __init__(self, content):
        self.content = content
        self.usage_metadata = {"input_tokens": 100, "output_tokens": 20}


class ScriptedLLM:
    """Replies to each prompt type: analysis, planner (from a list), diagnosis."""

    def __init__(self, plans, diagnosis=None, analysis=ANALYSIS, fail_analysis=False):
        self.plans = list(plans)
        self.diagnosis = diagnosis
        self.analysis = analysis
        self.fail_analysis = fail_analysis
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        if "complaint analyst" in prompt:
            if self.fail_analysis:
                raise TimeoutError("analysis timed out")
            return FakeMessage(json.dumps(self.analysis))
        if "investigation planner" in prompt:
            return FakeMessage(json.dumps(self.plans.pop(0)))
        return FakeMessage(json.dumps(self.diagnosis))

    def prompts_of(self, marker):
        return [prompt for prompt in self.prompts if marker in prompt]


class FakeSearch:
    document_types = ["fake"]

    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error
        self.calls = 0

    def search_with_report(self, query, customer_context, top_k=5):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.results), [{"source_id": "BUG-OLD", "reason": "status is superseded"}]


def plan(action, reason="test"):
    return {"action": action, "reason": reason, "questions": []}


DIAGNOSED = {
    "status": "diagnosed",
    "likely_cause": "Known defect BUG-CHK-217",
    "confidence": "high",
    "possible_causes": [
        {"cause": "BUG-CHK-217", "likelihood": "high",
         "supporting_ids": ["BUG-CHK-217", "BUG-MADE-UP"], "contradicting_ids": []},
    ],
    "supporting_evidence": [
        {"source_id": "BUG-CHK-217", "reason": "Matches region, version and flag"},
        {"source_id": "ACCT-006", "reason": "UK production with gift_card_v2"},
        {"source_id": "BUG-MADE-UP", "reason": "Not retrieved"},
    ],
    "contradictory_evidence": [],
    "recommended_action": "Disable gift_card_v2 after confirming capture status.",
    "escalation": {"team": "Payments L2", "when": "If the workaround fails",
                   "include": ["Correlation IDs"]},
    "rationale": "Defect metadata matches the account.",
}

FULL_RUN = [
    plan("customer_lookup"),
    plan("search_defects"),
    plan("search_tickets"),
    plan("diagnose"),
]


@pytest.fixture
def fake_tools(monkeypatch):
    tools = {
        "tickets": FakeSearch([UK_TICKET]),
        "defects": FakeSearch([UK_DEFECT]),
        "documents": FakeSearch([]),
    }
    monkeypatch.setattr(nodes, "ticket_tool", tools["tickets"])
    monkeypatch.setattr(nodes, "defect_tool", tools["defects"])
    monkeypatch.setattr(nodes, "document_tool", tools["documents"])
    return tools


def use_llm(monkeypatch, llm):
    monkeypatch.setattr(nodes, "llm", llm)
    return llm


def test_full_investigation_reaches_diagnosis(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")

    assert result["status"] == "diagnosed"
    assert result["customer_context"]["account_id"] == "ACCT-006"
    assert result["executed_tools"] == [
        "customer_lookup", "search_defects", "search_tickets"
    ]
    assert result["diagnosis"]["escalation"]["team"] == "Payments L2"


def test_invented_citations_are_removed(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")
    diagnosis = result["diagnosis"]

    # Retrieved evidence and the account record stay, the made-up ID goes.
    cited = [item["source_id"] for item in diagnosis["supporting_evidence"]]
    assert cited == ["BUG-CHK-217", "ACCT-006"]
    assert diagnosis["possible_causes"][0]["supporting_ids"] == ["BUG-CHK-217"]


def test_corroborated_defect_keeps_high_confidence(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))

    diagnosis = investigate("Checkout fails with gift card", "ACCT-006")["diagnosis"]

    assert diagnosis["confidence"] == "high"
    assert diagnosis["confidence_reason"].startswith("High: BUG-CHK-217")


def test_uncorroborated_high_is_capped_at_medium(monkeypatch, fake_tools):
    alone = {**DIAGNOSED, "supporting_evidence": [DIAGNOSED["supporting_evidence"][0]]}
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=alone))

    diagnosis = investigate("Checkout fails with gift card", "ACCT-006")["diagnosis"]

    assert diagnosis["confidence"] == "medium"
    assert "no second source" in diagnosis["confidence_reason"]


def test_analysis_marks_provided_metadata(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))

    result = investigate(
        "Checkout fails with gift card and discount",
        "ACCT-006",
        metadata={"version": "3.8.2", "region": "UK"},
    )
    facts = result["analysis"]["facts"]

    assert facts["version"] == {"value": "3.8.2", "source": "provided"}
    assert facts["region"]["source"] == "provided"
    assert facts["product_area"]["source"] == "inferred"
    assert "Checkout fails" in result["search_query"]


def test_analysis_failure_does_not_stop_the_run(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED, fail_analysis=True))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")

    assert result["trace"][0] == {
        "step": "analyze_complaint", "outcome": "error", "error": "analysis timed out"
    }
    assert result["status"] == "diagnosed"


def test_metadata_without_account_is_used_as_context(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_tickets"), plan("diagnose")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate(
        "Checkout fails with gift card and discount",
        None,
        metadata={"product": "Northstar Checkout", "version": "3.8.2", "region": "UK",
                  "environment": "production"},
    )

    assert result["customer_context"]["api_versions"] == {"Northstar Checkout": "3.8.2"}
    # The lookup is skipped because the context is already known.
    assert "customer_lookup" not in result["executed_tools"]


def test_missing_account_asks_for_details(monkeypatch, fake_tools):
    llm = use_llm(monkeypatch, ScriptedLLM(plans=[]))

    result = investigate("Checkout is broken. Please fix it immediately.", None)

    assert result["status"] == "clarification_required"
    assert result["diagnosis"]["clarifying_questions"] == nodes.NO_ACCOUNT_QUESTIONS
    assert llm.prompts_of("investigation planner") == []
    assert result["executed_tools"] == []


def test_answer_with_account_id_continues_the_investigation(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))

    result = investigate(
        "Checkout is broken. Please fix it immediately.",
        None,
        clarification_answers=[{
            "question": "Can you share your account ID?",
            "answer": "acct-006, it fails with gift cards",
        }],
    )

    assert result["account_id"] == "ACCT-006"
    assert result["status"] == "diagnosed"
    assert "Additional details from the customer" in result["complaint"]
    assert result["analysis"]["customer_answers"][0]["source"] == "stated"


def test_second_round_never_asks_again(monkeypatch, fake_tools):
    clarify = {
        "status": "clarification_required",
        "clarifying_questions": ["What is the postal code?"],
        "supporting_evidence": [{"source_id": "TICKET-1008", "reason": "similar"}],
    }
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("ask_clarification"),
               plan("ask_clarification"), plan("ask_clarification"),
               plan("ask_clarification")],
        diagnosis=clarify,
    ))

    result = investigate(
        "Tax on my Canadian orders is wrong",
        "ACCT-002",
        clarification_answers=[{"question": "Order ID?", "answer": "ORD-1"}],
    )

    assert result["status"] == "abstained"
    assert result["diagnosis"]["clarifying_questions"] == []
    assert result["diagnosis"]["information_needed"] == ["What is the postal code?"]


def test_no_account_after_answers_abstains(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=[]))

    result = investigate(
        "Checkout is broken. Please fix it immediately.",
        None,
        clarification_answers=[{"question": "Which product?", "answer": "checkout"}],
    )

    assert result["status"] == "abstained"
    assert result["diagnosis"]["information_needed"]


def test_unknown_account_abstains(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=[plan("customer_lookup")]))

    result = investigate("Checkout returns HTTP 500 on discounts", "ACCT-999")
    lookup = next(step for step in result["trace"] if step["step"] == "customer_lookup")

    assert result["status"] == "abstained"
    assert lookup["outcome"] == "error"


def test_search_failure_abstains_and_is_traced(monkeypatch, fake_tools):
    fake_tools["defects"].error = ConnectionError("Pinecone unavailable")
    llm = use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Checkout returns HTTP 500 after enabling new flow", "ACCT-001")
    diagnosis = result["diagnosis"]

    assert result["status"] == "abstained"
    assert diagnosis["likely_cause"] == "Insufficient evidence"
    assert diagnosis["supporting_evidence"] == []
    assert diagnosis["information_needed"] == ["Correlation ID"]

    errors = [step for step in result["trace"] if step.get("outcome") == "error"]
    assert errors and "Pinecone unavailable" in errors[0]["error"]

    # The diagnosis prompt must never have been sent.
    assert llm.prompts_of("Investigation Agent") == []


def test_simulated_failure_flag(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate(
        "Checkout returns HTTP 500 after enabling new flow",
        "ACCT-001",
        simulate_failure="search_defects",
    )
    failed = next(step for step in result["trace"] if step["step"] == "search_defects")

    assert result["status"] == "abstained"
    assert failed["error"] == "Simulated retrieval outage"
    assert fake_tools["defects"].calls == 0


def test_trace_records_sources_timings_and_usage(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")
    search = next(step for step in result["trace"] if step["step"] == "search_defects")

    assert search["source_ids"] == ["BUG-CHK-217"]
    assert search["filtered_out"] == [{"source_id": "BUG-OLD", "reason": "status is superseded"}]
    assert "duration_ms" in search and search["query"]

    # 1 analysis + 4 planner + 1 diagnosis call, 120 tokens each.
    assert result["metrics"]["llm_calls"] == 6
    assert result["metrics"]["input_tokens"] == 600
    assert result["request_id"]


def test_early_question_waits_for_lookup_and_searches(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("ask_clarification")] + FULL_RUN[1:],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Tax on my Canadian orders is wrong", "ACCT-006")

    assert result["executed_tools"][0] == "customer_lookup"
    assert "search_defects" in result["executed_tools"]


def test_repeated_tool_moves_on_to_diagnosis(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects"), plan("search_defects")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")

    assert fake_tools["defects"].calls == 1
    assert result["status"] == "diagnosed"


def test_unknown_planner_action_abstains(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=[{"action": "issue_refund"}]))

    result = investigate("Customers were charged twice, refund them", "ACCT-001")

    assert result["status"] == "abstained"


def test_tool_call_limit_stops_the_run(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects")],
    ))

    result = investigate(
        "Checkout fails with gift card and discount", "ACCT-006", max_tool_calls=2
    )

    assert result["status"] == "abstained"
    assert result["tool_calls"] == 2


def test_no_evidence_abstains_without_diagnosis_call(monkeypatch, fake_tools):
    fake_tools["defects"].results = []
    llm = use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects"), plan("diagnose")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Something odd happens at checkout", "ACCT-006")

    assert result["status"] == "abstained"
    assert result["diagnosis"]["information_needed"]
    assert llm.prompts_of("Investigation Agent") == []


def test_fix_recommended_is_a_valid_outcome(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_tickets"), plan("diagnose")],
        diagnosis={
            "status": "fix_recommended",
            "likely_cause": "Exemption certificate expired",
            "confidence": "high",
            "supporting_evidence": [
                {"source_id": "ACCT-005", "reason": "certificate expired"},
                {"source_id": "TICKET-1008", "reason": "stand-in for a matching ticket"},
            ],
            "recommended_action": "Renew the exemption certificate.",
        },
    ))

    result = investigate("We are charged tax but should be exempt", "ACCT-005")

    assert result["status"] == "fix_recommended"
    assert result["diagnosis"]["confidence"] == "high"
    # Keys the model left out are still present.
    assert result["diagnosis"]["contradictory_evidence"] == []
    assert result["diagnosis"]["possible_causes"] == []


def test_failed_workaround_is_escalated_not_questioned(monkeypatch, fake_tools):
    analysis = {
        **ANALYSIS,
        "attempted_fixes": {"value": "Disabled gift_card_v2, still failing", "source": "stated"},
    }
    clarify = {
        "status": "clarification_required",
        "clarifying_questions": ["Is the flag really disabled?"],
        "supporting_evidence": [{"source_id": "BUG-CHK-217", "reason": "same symptom"}],
    }
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=clarify, analysis=analysis))

    result = investigate("Disabled the flag as advised but checkout still fails", "ACCT-006")
    diagnosis = result["diagnosis"]

    assert result["status"] == "escalated"
    assert diagnosis["clarifying_questions"] == []
    assert diagnosis["information_needed"] == ["Is the flag really disabled?"]
    assert diagnosis["escalation"]["team"] == "L2 support"


def test_api_accepts_missing_account(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=[]))
    client = TestClient(app)

    response = client.post(
        "/investigate",
        json={"complaint": "Checkout is broken. Please fix it immediately."},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "clarification_required"
    assert len(body["diagnosis"]["clarifying_questions"]) == 3
    assert body["analysis"]["facts"]["symptom"]["source"] == "stated"
    assert body["metrics"]["llm_calls"] == 1


def test_api_accepts_tenant_id_and_metadata(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=FULL_RUN, diagnosis=DIAGNOSED))
    client = TestClient(app)

    response = client.post("/investigate", json={
        "complaint": "Checkout fails with gift card and discount",
        "tenant_id": "ACCT-006",
        "version": "3.8.2",
    })

    assert response.status_code == 200
    body = response.json()
    assert body["customer_context"]["account_id"] == "ACCT-006"
    assert body["diagnosis"]["escalation"]["team"] == "Payments L2"


def test_api_rejects_short_complaint():
    client = TestClient(app)

    response = client.post("/investigate", json={"complaint": "   broken  "})

    assert response.status_code == 422


def test_api_rejects_unknown_failure_target():
    client = TestClient(app)

    response = client.post("/investigate", json={
        "complaint": "Checkout is broken. Please fix it immediately.",
        "simulate_failure": "customer_lookup",
    })

    assert response.status_code == 422
