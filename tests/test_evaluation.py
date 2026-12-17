"""Runs data/evaluation_cases.json against the real OpenAI and Pinecone.

Skipped by default. Run with:  pytest -m live -v
For a results table instead, use:  python scripts/run_evaluation.py
"""

import pytest

from app.evaluation import check_case, load_cases, run_case


CASES = load_cases()


@pytest.mark.live
@pytest.mark.parametrize("case", CASES, ids=[case["case_id"] for case in CASES])
def test_evaluation_case(case):
    result = run_case(case)
    problems = check_case(case, result)

    assert not problems, (
        f"{'; '.join(problems)}. Rationale: {result['diagnosis'].get('rationale')}"
    )
