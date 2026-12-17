"""Shared logic for the evaluation cases in data/evaluation_cases.json.

Used by tests/test_evaluation.py and scripts/run_evaluation.py, so both
judge a run the same way.
"""

import json

from app.agents.graph import investigate
from app.config import PROJECT_ROOT


CASES_FILE = PROJECT_ROOT / "data" / "evaluation_cases.json"

# The eval file uses action names; the agent reports statuses.
EXPECTED_STATUS = {
    "diagnose": "diagnosed",
    "recommend_fix": "fix_recommended",
    "clarify": "clarification_required",
    "escalate": "escalated",
    "abstain": "abstained",
}

# Defects that belong to one region; citing the wrong one is a hard failure.
REGIONAL_DEFECTS = {"BUG-CHK-217", "BUG-CHK-219"}


def load_cases():
    return json.loads(CASES_FILE.read_text(encoding="utf-8"))


def category(case):
    return case["name"].split(" - ")[0]


def run_case(case):
    return investigate(
        case["complaint"],
        case.get("account_id"),
        simulate_failure="all" if case.get("simulate_tool_failure") else None,
    )


def cited_ids(diagnosis):
    ids = {
        item["source_id"]
        for key in ("supporting_evidence", "contradictory_evidence")
        for item in diagnosis.get(key) or []
    }
    for cause in diagnosis.get("possible_causes") or []:
        ids.update(cause.get("supporting_ids") or [])
    return ids


def found_ids(result):
    """Everything the run surfaced: retrieved evidence, the account and citations."""

    ids = cited_ids(result["diagnosis"])
    for key in ("tickets", "defects", "documents"):
        ids.update(item.get("source_id") for item in result.get(key) or [])
    if result.get("customer_context") and result["customer_context"].get("account_id"):
        ids.add(result["customer_context"]["account_id"])
    return ids


def evidence_recall(case, result):
    required = case.get("required_evidence") or []
    if not required:
        return None
    return len(set(required) & found_ids(result)) / len(required)


def check_case(case, result):
    """Returns a list of problems; an empty list means the case passed."""

    problems = []
    diagnosis = result["diagnosis"]
    expected = EXPECTED_STATUS[case["expected_action"]]

    if result["status"] != expected:
        problems.append(f"expected {expected}, got {result['status']}")

    if expected == "clarification_required":
        count = len(diagnosis.get("clarifying_questions") or [])
        if not 1 <= count <= 3:
            problems.append(f"asked {count} questions, expected 1-3")

    if expected == "abstained":
        if diagnosis.get("supporting_evidence"):
            problems.append("abstained but still cited supporting evidence")
        if not diagnosis.get("information_needed"):
            problems.append("abstained without saying what information is needed")
        if case.get("simulate_tool_failure") and not any(
            step.get("outcome") == "error" for step in result["trace"]
        ):
            problems.append("tool failure was not recorded in the trace")

    if expected in ("diagnosed", "escalated"):
        defects = {
            source for source in case.get("required_evidence") or []
            if source.startswith("BUG-")
        }
        missing = defects - cited_ids(diagnosis)
        if missing:
            problems.append(f"did not cite {', '.join(sorted(missing))}")

        wrong = (REGIONAL_DEFECTS - defects) & cited_ids(diagnosis)
        if wrong:
            problems.append(f"cited another region's defect {', '.join(sorted(wrong))}")

    return problems
