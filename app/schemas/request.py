from pydantic import BaseModel, Field, field_validator


class ComplaintRequest(BaseModel):
    complaint: str = Field(min_length=10, max_length=4000)

    # Optional because real complaints often arrive without one. The agent
    # asks for it instead of failing.
    account_id: str | None = Field(default=None, max_length=50)

    @field_validator("complaint")
    @classmethod
    def strip_complaint(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("Complaint must be at least 10 characters.")
        return value

    @field_validator("account_id")
    @classmethod
    def blank_account_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None
