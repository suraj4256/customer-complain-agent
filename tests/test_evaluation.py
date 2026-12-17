"""Runs data/evaluation_cases.json against the real OpenAI and Pinecone.

Skipped by default. Run with:  pytest -m live -v
"""

import json

import pytest

from app.agents import nodes
from app.agents.graph import investigate
from app.config import PROJECT_ROOT


CASES = json.loads(
    (PROJECT_ROOT / "data" / "evaluation_cases.json").read_text(encoding="utf-8")
)

# The eval file uses action names; the agent reports statuses.
EXPECTED_STATUS = {
    "diagnose": "diagnosed",
    "recommend_fix": "fix_recommended",
    "clarify": "clarification_required",
    "abstain": "abstained",
}


class BrokenSearch:
    def search(self, *args, **kwargs):
        raise ConnectionError("Simulated Pinecone outage")


def cited_ids(diagnosis):
    return {
        item["source_id"]
        for key in ("supporting_evidence", "contradictory_evidence")
        for item in diagnosis.get(key) or []
    }


@pytest.mark.live
@pytest.mark.parametrize("case", CASES, ids=[case["case_id"] for case in CASES])
def test_evaluation_case(case, monkeypatch):
    if case.get("simulate_tool_failure"):
        for name in ("ticket_tool", "defect_tool", "document_tool"):
            monkeypatch.setattr(nodes, name, BrokenSearch())

    result = investigate(case["complaint"], case["account_id"])
    diagnosis = result["diagnosis"]

    expected = EXPECTED_STATUS[case["expected_action"]]
    assert result["status"] == expected, (
        f"expected {expected}, got {result['status']}: {diagnosis.get('rationale')}"
    )

    if expected == "clarification_required":
        assert diagnosis["clarifying_questions"]
        assert len(diagnosis["clarifying_questions"]) <= 3

    if expected == "abstained":
        assert not diagnosis["supporting_evidence"]
        assert any(step.get("outcome") == "error" for step in result["trace"])

    # For a defect diagnosis, the specific defect has to be cited.
    if expected == "diagnosed":
        defects = [
            source for source in case.get("required_evidence", [])
            if source.startswith("BUG-")
        ]
        assert set(defects) <= cited_ids(diagnosis)

        # A different region's defect must never be cited.
        wrong = {"BUG-CHK-217", "BUG-CHK-219"} - set(defects)
        assert not wrong & cited_ids(diagnosis)
