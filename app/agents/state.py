from typing import Any, TypedDict


class InvestigationState(TypedDict, total=False):
    request_id: str

    # User input. account_id can be missing; the agent then asks for it.
    complaint: str
    account_id: str | None
    metadata: dict[str, str]
    clarification_answers: list[dict[str, str]]
    simulate_failure: str | None

    # Complaint analysis
    analysis: dict[str, Any]
    search_query: str

    # Customer information
    customer_context: dict[str, Any] | None

    # Retrieved evidence
    tickets: list[dict]
    defects: list[dict]
    documents: list[dict]

    # Planner decisions
    next_action: str
    action_reason: str
    clarifying_questions: list[str]

    # Investigation limits and tracking
    executed_tools: list[str]
    tool_calls: int
    max_tool_calls: int
    iteration_count: int
    max_iterations: int

    # Usage, for latency and cost reporting
    llm_calls: int
    input_tokens: int
    output_tokens: int
    metrics: dict[str, int]

    # Final outcome
    diagnosis: dict[str, Any]
    trace: list[dict]
    status: str
    error: str
