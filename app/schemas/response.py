from typing import Any, Literal

from pydantic import BaseModel, Field


Status = Literal[
    "diagnosed",
    "fix_recommended",
    "clarification_required",
    "escalated",
    "abstained",
]

Confidence = Literal["high", "medium", "low", "none"]


class EvidenceCitation(BaseModel):
    source_id: str
    reason: str = ""


class Diagnosis(BaseModel):
    status: Status
    likely_cause: str | None = None
    confidence: Confidence = "none"
    supporting_evidence: list[EvidenceCitation] = Field(default_factory=list)
    contradictory_evidence: list[EvidenceCitation] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    recommended_action: str | None = None
    information_needed: list[str] = Field(default_factory=list)
    rationale: str | None = None


class InvestigationResponse(BaseModel):
    status: Status
    diagnosis: Diagnosis
    customer_context: dict[str, Any] | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    trace: list[dict[str, Any]] = Field(default_factory=list)
    error: str | None = None
