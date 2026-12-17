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


class FakeMessage:
    def __init__(self, content):
        self.content = content


class ScriptedLLM:
    """Answers planner prompts from a list and diagnosis prompts with one reply."""

    def __init__(self, plans, diagnosis=None):
        self.plans = list(plans)
        self.diagnosis = diagnosis
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        if "investigation planner" in prompt:
            return FakeMessage(json.dumps(self.plans.pop(0)))
        return FakeMessage(json.dumps(self.diagnosis))


class FakeSearch:
    def __init__(self, results=None, error=None):
        self.results = results or []
        self.error = error
        self.calls = 0

    def search(self, query, customer_context, top_k=5):
        self.calls += 1
        if self.error:
            raise self.error
        return list(self.results)


def plan(action, reason="test"):
    return {"action": action, "reason": reason, "questions": []}


DIAGNOSED = {
    "status": "diagnosed",
    "likely_cause": "Known defect BUG-CHK-217",
    "confidence": "high",
    "supporting_evidence": [
        {"source_id": "BUG-CHK-217", "reason": "Matches region, version and flag"},
        {"source_id": "ACCT-006", "reason": "UK production with gift_card_v2"},
        {"source_id": "BUG-MADE-UP", "reason": "Not retrieved"},
    ],
    "contradictory_evidence": [],
    "clarifying_questions": [],
    "recommended_action": "Disable gift_card_v2 after confirming capture status.",
    "information_needed": [],
    "rationale": "Defect metadata matches the account.",
}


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
    use_llm(monkeypatch, ScriptedLLM(
        plans=[
            plan("customer_lookup"),
            plan("search_defects"),
            plan("search_tickets"),
            plan("diagnose"),
        ],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")

    assert result["status"] == "diagnosed"
    assert result["customer_context"]["account_id"] == "ACCT-006"
    assert result["executed_tools"] == [
        "customer_lookup", "search_defects", "search_tickets"
    ]
    assert result["tool_calls"] == 3


def test_invented_citations_are_removed(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects"), plan("diagnose")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Checkout fails with gift card and discount", "ACCT-006")
    cited = [item["source_id"] for item in result["diagnosis"]["supporting_evidence"]]

    # Retrieved evidence and the account record stay, the made-up ID goes.
    assert cited == ["BUG-CHK-217", "ACCT-006"]


def test_missing_account_asks_for_details_without_calling_llm(monkeypatch, fake_tools):
    llm = use_llm(monkeypatch, ScriptedLLM(plans=[]))

    result = investigate("Checkout is broken. Please fix it immediately.", None)

    assert result["status"] == "clarification_required"
    assert result["diagnosis"]["clarifying_questions"] == nodes.NO_ACCOUNT_QUESTIONS
    assert llm.prompts == []
    assert result["executed_tools"] == []


def test_unknown_account_abstains(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(plans=[plan("customer_lookup")]))

    result = investigate("Checkout returns HTTP 500 on discounts", "ACCT-999")

    assert result["status"] == "abstained"
    assert result["trace"][1]["step"] == "customer_lookup"
    assert result["trace"][1]["outcome"] == "error"


def test_search_failure_abstains_and_is_traced(monkeypatch, fake_tools):
    fake_tools["defects"].error = ConnectionError("Pinecone unavailable")
    llm = use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_defects")],
        diagnosis=DIAGNOSED,
    ))

    result = investigate("Checkout returns HTTP 500 after enabling new flow", "ACCT-001")

    assert result["status"] == "abstained"
    assert result["diagnosis"]["supporting_evidence"] == []
    assert result["diagnosis"]["likely_cause"] is None

    errors = [step for step in result["trace"] if step.get("outcome") == "error"]
    assert errors and "Pinecone unavailable" in errors[0]["error"]

    # The diagnosis prompt must never have been sent.
    assert not any("Investigation Agent" in prompt for prompt in llm.prompts)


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
    assert len(llm.prompts) == 3


def test_fix_recommended_is_a_valid_outcome(monkeypatch, fake_tools):
    use_llm(monkeypatch, ScriptedLLM(
        plans=[plan("customer_lookup"), plan("search_tickets"), plan("diagnose")],
        diagnosis={
            "status": "fix_recommended",
            "likely_cause": "Exemption certificate expired",
            "confidence": "high",
            "supporting_evidence": [{"source_id": "ACCT-005", "reason": "expired"}],
            "recommended_action": "Renew the exemption certificate.",
        },
    ))

    result = investigate("We are charged tax but should be exempt", "ACCT-005")

    assert result["status"] == "fix_recommended"
    # Keys the model left out are still present.
    assert result["diagnosis"]["contradictory_evidence"] == []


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


def test_api_rejects_short_complaint():
    client = TestClient(app)

    response = client.post("/investigate", json={"complaint": "   broken  "})

    assert response.status_code == 422
