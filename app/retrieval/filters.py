INACTIVE_STATUSES = {"draft", "deprecated", "superseded", "archived"}


def parse_version(version) -> tuple[int, ...]:
    parts = []
    for part in str(version).split("."):
        if not part.isdigit():
            break
        parts.append(int(part))
    return tuple(parts)


def version_matches(evidence_version: str | None,
                    customer_version: str | None) -> bool:
    """Exact match, a family like "2.9.x", or "all"/empty for any version."""

    if not evidence_version or evidence_version.lower() == "all":
        return True

    if not customer_version:
        return False

    if evidence_version == customer_version:
        return True

    # Example: 2.9.x matches 2.9.4
    if evidence_version.endswith(".x"):
        prefix = evidence_version[:-1]
        return customer_version.startswith(prefix)

    return False


def applicability_issue(evidence: dict, customer_context: dict) -> str | None:
    """Why this evidence doesn't apply to the customer, or None if it does."""

    status = (evidence.get("status") or "").lower()
    if status in INACTIVE_STATUSES:
        return f"status is {status}"

    customer_region = (customer_context.get("region") or "").lower()
    evidence_region = evidence.get("region")
    if evidence_region and evidence_region.lower() not in ("all", "global", customer_region):
        return f"region {evidence_region} does not match {customer_region.upper() or 'unknown'}"

    customer_environment = (customer_context.get("environment") or "").lower()
    evidence_environment = evidence.get("environment")
    if evidence_environment and evidence_environment.lower() not in ("all", customer_environment):
        return (
            f"environment {evidence_environment} does not match "
            f"{customer_environment or 'unknown'}"
        )

    product = evidence.get("product")
    customer_version = (
        (customer_context.get("api_versions") or {}).get(product)
        or customer_context.get("version")
    )
    if not version_matches(evidence.get("version"), customer_version):
        return (
            f"version {evidence.get('version')} does not match "
            f"{customer_version or 'unknown'}"
        )

    # A fixed defect can't be the cause once the customer runs the fixed version.
    fixed_in = evidence.get("fixed_in")
    if (
        status == "fixed"
        and fixed_in
        and customer_version
        and parse_version(customer_version) >= parse_version(fixed_in)
    ):
        return f"already fixed in {fixed_in}"

    # A release note's feature_flag is the flag that release introduced,
    # which matters to every account on that version, not a requirement.
    if evidence.get("document_type") == "release_note":
        return None

    required_flag = evidence.get("feature_flag")
    enabled_flags = [
        flag.lower() for flag in customer_context.get("feature_flags") or []
    ]
    if (
        required_flag
        and required_flag.lower() != "all"
        and required_flag.lower() not in enabled_flags
    ):
        return f"requires feature flag {required_flag}"

    return None


def is_applicable(evidence: dict, customer_context: dict) -> bool:
    return applicability_issue(evidence, customer_context) is None


def rank_evidence(items: list[dict]) -> list[dict]:
    # Newest first, so a current record beats an older one that reads similarly.
    return sorted(
        items,
        key=lambda item: (item.get("published_at") or "", item.get("score") or 0),
        reverse=True,
    )
