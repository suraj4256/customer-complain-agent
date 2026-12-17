from typing import TypedDict, Any


class InvestigationState(TypedDict, total=False):
    # User input. account_id can be missing; the agent then asks for it.
    complaint: str
    account_id: str | None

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

    # Final outcome
    diagnosis: dict[str, Any]
    trace: list[dict]
    status: str
    error: str