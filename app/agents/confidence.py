LEVELS = ["none", "low", "medium", "high"]
RESOLVED_STATUSES = {"diagnosed", "fix_recommended"}


def normalize_level(value) -> str:
    level = str(value or "").strip().lower()
    return level if level in LEVELS else "low"


def lower_of(first: str, second: str) -> str:
    return first if LEVELS.index(first) <= LEVELS.index(second) else second


def rule_confidence(status, supporting, contradictory, evidence_types):
    """Highest confidence the cited evidence allows, plus the reason.

    evidence_types maps each known source ID to its document_type, with the
    customer's account ID mapped to "customer_record".
    """

    if status == "abstained":
        return "none", "No conclusion was reached."

    cited = [item["source_id"] for item in supporting]
    if not cited:
        return "low", "Capped at low: no evidence was cited."

    # The anchor is the record that actually explains the complaint: a known
    # defect, or the account's own settings when the fix is on their side.
    anchors = [
        source_id for source_id in cited
        if evidence_types.get(source_id) == "known_defect"
        or (status == "fix_recommended"
            and evidence_types.get(source_id) == "customer_record")
    ]
    others = [source_id for source_id in cited if source_id not in anchors[:1]]
    contradicting = [item["source_id"] for item in contradictory]

    if anchors and others and not contradicting and status in RESOLVED_STATUSES:
        return "high", (
            f"High: {anchors[0]} applies to this account and is backed by "
            f"{', '.join(others)}, with nothing contradicting it."
        )

    gaps = []
    if status not in RESOLVED_STATUSES:
        gaps.append(f"the outcome is {status}")
    if not anchors:
        gaps.append("no applicable known defect or account record explains it")
    if not others:
        gaps.append("no second source backs it up")
    if contradicting:
        gaps.append(f"contradicted by {', '.join(contradicting)}")

    return "medium", "Capped at medium: " + "; ".join(gaps) + "."
