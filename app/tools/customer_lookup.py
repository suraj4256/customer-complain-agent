
import json
from pathlib import Path
from typing import Any


DATA_FILE = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "customers.json"
)


class CustomerLookupError(Exception):
    """Raised when customer lookup cannot be completed."""


def load_customers() -> list[dict[str, Any]]:
    """Load customer records from the JSON dataset."""

    try:
        with DATA_FILE.open("r", encoding="utf-8") as file:
            customers = json.load(file)

    except FileNotFoundError as exc:
        raise CustomerLookupError(
            f"Customer data file not found: {DATA_FILE}"
        ) from exc

    except json.JSONDecodeError as exc:
        raise CustomerLookupError(
            "Customer data contains invalid JSON."
        ) from exc

    if not isinstance(customers, list):
        raise CustomerLookupError(
            "Customer data must contain a JSON array."
        )

    return customers


def get_customer_by_id(account_id: str) -> dict[str, Any]:
    """
    Retrieve customer context using account_id.
    """

    if not account_id or not account_id.strip():
        raise CustomerLookupError(
            "A valid account_id is required."
        )

    customers = load_customers()

    for customer in customers:

        if not isinstance(customer, dict):
            continue

        if customer.get("account_id") == account_id.strip():

            required_fields = [
                "region",
                "environment",
                "products",
                "api_versions",
                "feature_flags"
            ]

            missing_fields = [
                field
                for field in required_fields
                if field not in customer
            ]

            if missing_fields:
                raise CustomerLookupError(
                    f"Customer {account_id} is missing fields: "
                    f"{', '.join(missing_fields)}"
                )

            return customer

    raise CustomerLookupError(
        f"Customer account not found: {account_id}"
    )
