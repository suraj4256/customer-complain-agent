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


class PossibleCause(BaseModel):
    cause: str
    likelihood: Literal["high", "medium", "low"] = "low"
    supporting_ids: list[str] = Field(default_factory=list)
    contradicting_ids: list[str] = Field(default_factory=list)


class Escalation(BaseModel):
    team: str
    when: str | None = None
    include: list[str] = Field(default_factory=list)


class Diagnosis(BaseModel):
    status: Status
    likely_cause: str | None = None
    possible_causes: list[PossibleCause] = Field(default_factory=list)
    confidence: Confidence = "none"
    confidence_reason: str | None = None
    supporting_evidence: list[EvidenceCitation] = Field(default_factory=list)
    contradictory_evidence: list[EvidenceCitation] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list)
    recommended_action: str | None = None
    escalation: Escalation | None = None
    information_needed: list[str] = Field(default_factory=list)
    rationale: str | None = None


class Metrics(BaseModel):
    duration_ms: int = 0
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0


class InvestigationResponse(BaseModel):
    request_id: str | None = None
    status: Status
    diagnosis: Diagnosis
    analysis: dict[str, Any] = Field(default_factory=dict)
    customer_context: dict[str, Any] | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    trace: list[dict[str, Any]] = Field(default_factory=list)
    metrics: Metrics = Field(default_factory=Metrics)
    error: str | None = None
