import pytest

from app.retrieval.filters import is_applicable, version_matches


UK_CUSTOMER = {
    "region": "UK",
    "environment": "production",
    "api_versions": {"Northstar Checkout": "3.8.2"},
    "feature_flags": ["gift_card_v2"],
}


def evidence(**overrides):
    item = {
        "document_type": "known_defect",
        "product": "Northstar Checkout",
        "version": "3.8.2",
        "region": "UK",
        "environment": "production",
        "feature_flag": "gift_card_v2",
    }
    item.update(overrides)
    return item


@pytest.mark.parametrize(
    "evidence_version, customer_version, expected",
    [
        ("3.8.2", "3.8.2", True),
        ("3.8.2", "3.8.1", False),
        ("3.8.x", "3.8.2", True),
        ("3.8.x", "3.9.0", False),
        ("all", "1.0.0", True),
        (None, None, True),
        ("3.8.2", None, False),
    ],
)
def test_version_matches(evidence_version, customer_version, expected):
    assert version_matches(evidence_version, customer_version) is expected


def test_matching_defect_applies():
    assert is_applicable(evidence(), UK_CUSTOMER)


def test_global_region_applies_everywhere():
    assert is_applicable(evidence(region="global"), UK_CUSTOMER)


def test_other_region_is_rejected():
    # BUG-CHK-219 is US-only and must not be blamed for a UK complaint.
    assert not is_applicable(evidence(region="US"), UK_CUSTOMER)


def test_other_environment_is_rejected():
    assert not is_applicable(evidence(environment="staging"), UK_CUSTOMER)


def test_environment_all_applies():
    assert is_applicable(evidence(environment="all"), UK_CUSTOMER)


def test_wrong_version_is_rejected():
    assert not is_applicable(evidence(version="3.8.1"), UK_CUSTOMER)


def test_missing_feature_flag_is_rejected():
    assert not is_applicable(
        evidence(feature_flag="checkout_orchestrator_v2"), UK_CUSTOMER
    )


def test_feature_flag_all_applies():
    assert is_applicable(evidence(feature_flag="all"), UK_CUSTOMER)


def test_feature_flag_match_ignores_case():
    assert is_applicable(evidence(feature_flag="GIFT_CARD_V2"), UK_CUSTOMER)


def test_release_note_ignores_the_flag_it_introduced():
    # REL-382 introduced checkout_orchestrator_v2, but every 3.8.2 account
    # got the release, so it's still relevant to accounts without the flag.
    note = evidence(
        document_type="release_note",
        region="global",
        feature_flag="checkout_orchestrator_v2",
    )
    assert is_applicable(note, UK_CUSTOMER)


def test_release_note_still_checks_version():
    note = evidence(document_type="release_note", version="3.8.1")
    assert not is_applicable(note, UK_CUSTOMER)


def test_version_comes_from_the_evidence_product():
    customer = {
        **UK_CUSTOMER,
        "api_versions": {
            "Northstar Checkout": "3.8.2",
            "Northstar Payments": "2.9.4",
        },
    }
    payments_doc = evidence(product="Northstar Payments", version="2.9.x",
                            feature_flag="all")
    assert is_applicable(payments_doc, customer)
