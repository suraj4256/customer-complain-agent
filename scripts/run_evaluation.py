"""Runs every evaluation case and writes evaluation/results.md and results.json.

Usage (from the project root):  python scripts/run_evaluation.py
"""

import json
import logging
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings  # noqa: E402
from app.evaluation import (  # noqa: E402
    EXPECTED_STATUS,
    category,
    check_case,
    cited_ids,
    evidence_recall,
    load_cases,
    run_case,
)


OUTPUT_DIR = PROJECT_ROOT / "evaluation"

# Approximate list prices in USD per 1M tokens (input, output). Only used for
# a rough cost estimate in the report; check current pricing before relying on it.
PRICES = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4.1-mini": (0.40, 1.60),
}
PRICE_PER_M_INPUT, PRICE_PER_M_OUTPUT = PRICES.get(settings.OPENAI_MODEL, (0.40, 1.60))


def estimate_cost(metrics):
    return (
        metrics.get("input_tokens", 0) * PRICE_PER_M_INPUT
        + metrics.get("output_tokens", 0) * PRICE_PER_M_OUTPUT
    ) / 1_000_000


def evaluate(case):
    start = time.perf_counter()
    try:
        result = run_case(case)
    except Exception as exc:
        # A crash counts as a failed case, it shouldn't stop the whole run.
        return {
            "case_id": case["case_id"],
            "category": category(case),
            "expected": EXPECTED_STATUS[case["expected_action"]],
            "actual": "crashed",
            "passed": False,
            "problems": [f"crashed: {exc}"],
            "duration_ms": round((time.perf_counter() - start) * 1000),
        }

    problems = check_case(case, result)
    diagnosis = result["diagnosis"]
    metrics = result["metrics"]
    recall = evidence_recall(case, result)

    return {
        "case_id": case["case_id"],
        "category": category(case),
        "expected": EXPECTED_STATUS[case["expected_action"]],
        "actual": result["status"],
        "passed": not problems,
        "problems": problems,
        "cited": sorted(cited_ids(diagnosis)),
        "evidence_recall": recall,
        "confidence": diagnosis.get("confidence"),
        "expected_confidence": case.get("expected_confidence"),
        "likely_cause": diagnosis.get("likely_cause"),
        "rationale": diagnosis.get("rationale"),
        "duration_ms": metrics["duration_ms"],
        "llm_calls": metrics["llm_calls"],
        "tokens": metrics["input_tokens"] + metrics["output_tokens"],
        "cost_usd": estimate_cost(metrics),
    }


def write_markdown(rows, path):
    passed = sum(row["passed"] for row in rows)
    timed = [row for row in rows if "tokens" in row]
    total_ms = sum(row["duration_ms"] for row in rows)
    total_tokens = sum(row["tokens"] for row in timed)
    total_cost = sum(row["cost_usd"] for row in timed)

    lines = [
        "# Evaluation results",
        "",
        f"Model: `{settings.OPENAI_MODEL}` · generated {time.strftime('%Y-%m-%d %H:%M')}",
        "",
        f"**{passed} of {len(rows)} cases passed.**",
        "",
        "| Case | Category | Expected | Actual | Pass | Cited | Evidence recall "
        "| Confidence (expected) | Latency | Tokens |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]

    for row in rows:
        recall = row.get("evidence_recall")
        lines.append(
            f"| {row['case_id']} | {row['category']} | {row['expected']} "
            f"| {row['actual']} | {'yes' if row['passed'] else '**no**'} "
            f"| {', '.join(row.get('cited') or []) or '-'} "
            f"| {'-' if recall is None else f'{recall:.0%}'} "
            f"| {row.get('confidence', '-')} ({row.get('expected_confidence') or '-'}) "
            f"| {row['duration_ms'] / 1000:.1f}s | {row.get('tokens', '-')} |"
        )

    lines += [
        "",
        "## Latency and cost",
        "",
        f"- Total time: {total_ms / 1000:.1f}s, average "
        f"{total_ms / max(len(rows), 1) / 1000:.1f}s per case",
        f"- Total tokens: {total_tokens}, average "
        f"{total_tokens // max(len(timed), 1)} per case",
        f"- Approximate cost: ${total_cost:.4f} for the whole run "
        f"(list prices ${PRICE_PER_M_INPUT}/1M input, ${PRICE_PER_M_OUTPUT}/1M output)",
        "",
        "Evidence recall is the share of a case's `required_evidence` IDs that the "
        "run retrieved or cited. Confidence is reported but not part of pass/fail.",
        "",
        "## Failure analysis",
        "",
    ]

    failures = [row for row in rows if not row["passed"]]
    if not failures:
        lines.append("No failures in this run.")
    for row in failures:
        lines += [
            f"### {row['case_id']} ({row['category']})",
            "",
            f"- Problems: {'; '.join(row['problems'])}",
            f"- Agent's cause: {row.get('likely_cause') or '-'}",
            f"- Agent's rationale: {row.get('rationale') or '-'}",
            "",
        ]

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    # Keep the console readable; the per-step agent logs are in the trace anyway.
    logging.basicConfig(level=logging.WARNING)

    OUTPUT_DIR.mkdir(exist_ok=True)
    rows = []

    for case in load_cases():
        row = evaluate(case)
        rows.append(row)
        print(
            f"{row['case_id']}: {'PASS' if row['passed'] else 'FAIL'} "
            f"({row['actual']}, {row['duration_ms'] / 1000:.1f}s) "
            f"{'; '.join(row['problems'])}"
        )

    (OUTPUT_DIR / "results.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    write_markdown(rows, OUTPUT_DIR / "results.md")

    passed = sum(row["passed"] for row in rows)
    print(f"\n{passed}/{len(rows)} passed. Report: evaluation/results.md")


if __name__ == "__main__":
    main()
