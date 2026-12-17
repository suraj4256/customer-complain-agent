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


def is_applicable(
    evidence: dict,
    customer_context: dict
) -> bool:

    # Region: global/all evidence applies across regions.
    evidence_region = evidence.get("region")

    if evidence_region and evidence_region.lower() not in (
        "all",
        "global",
        customer_context.get("region", "").lower()
    ):
        return False

    # Environment: all applies to every environment.
    evidence_environment = evidence.get("environment")

    if evidence_environment and evidence_environment.lower() not in (
        "all",
        customer_context.get("environment", "").lower()
    ):
        return False

    # Product-specific customer version.
    product = evidence.get("product")
    api_versions = customer_context.get("api_versions", {})

    customer_version = (
        api_versions.get(product)
        or customer_context.get("version")
    )

    if not version_matches(evidence.get("version"), customer_version):
        return False

    # A release note's feature_flag is the flag that release introduced,
    # which matters to every account on that version, not a requirement.
    if evidence.get("document_type") == "release_note":
        return True

    required_flag = evidence.get("feature_flag")
    enabled_flags = [
        flag.lower() for flag in customer_context.get("feature_flags", [])
    ]

    if (
        required_flag
        and required_flag.lower() != "all"
        and required_flag.lower() not in enabled_flags
    ):
        return False

    return True
