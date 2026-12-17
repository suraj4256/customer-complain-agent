from typing import Literal

from pydantic import AliasChoices, BaseModel, Field, field_validator


SimulatedFailure = Literal[
    "search_tickets",
    "search_defects",
    "search_documents",
    "all",
]


class ClarificationAnswer(BaseModel):
    question: str = Field(max_length=500)
    answer: str = Field(max_length=1000)


class ComplaintRequest(BaseModel):
    complaint: str = Field(min_length=10, max_length=4000)

    # Optional because real complaints often arrive without one. The agent
    # asks for it instead of failing. "tenant_id" is accepted as a synonym.
    account_id: str | None = Field(
        default=None,
        max_length=50,
        validation_alias=AliasChoices("account_id", "tenant_id"),
    )

    product: str | None = Field(default=None, max_length=100)
    version: str | None = Field(default=None, max_length=30)
    region: str | None = Field(default=None, max_length=30)
    environment: str | None = Field(default=None, max_length=30)

    # Filled on the second round, after the agent asked questions.
    clarification_answers: list[ClarificationAnswer] = Field(
        default_factory=list, max_length=3
    )

    simulate_failure: SimulatedFailure | None = None

    @field_validator("complaint")
    @classmethod
    def strip_complaint(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Complaint must be at least 10 characters.")
        return value

    @field_validator("account_id", "product", "version", "region", "environment")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    def metadata(self) -> dict[str, str]:
        fields = ("product", "version", "region", "environment")
        return {field: getattr(self, field) for field in fields if getattr(self, field)}
