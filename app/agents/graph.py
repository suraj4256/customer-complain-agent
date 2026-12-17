import logging
import re
import time
import uuid

from langgraph.graph import END, StateGraph

from app.agents.nodes import (
    TOOL_ACTIONS,
    analyze_node,
    diagnosis_node,
    execute_tool_node,
    planner_decision_node,
    planner_node,
)
from app.agents.state import InvestigationState


logger = logging.getLogger("northstar.agent")

ACCOUNT_PATTERN = re.compile(r"\bACCT-\d+\b", re.IGNORECASE)


def route_after_planner(state):
    action = state.get("next_action")

    if action in TOOL_ACTIONS:
        return "execute_tool"
    if action == "diagnose":
        return "diagnosis"
    return "planner_decision"


def build_graph():
    workflow = StateGraph(InvestigationState)

    workflow.add_node("analyze", analyze_node)
    workflow.add_node("planner", planner_node)
    workflow.add_node("execute_tool", execute_tool_node)
    workflow.add_node("diagnosis", diagnosis_node)
    workflow.add_node("planner_decision", planner_decision_node)

    workflow.set_entry_point("analyze")
    workflow.add_edge("analyze", "planner")

    workflow.add_conditional_edges(
        "planner",
        route_after_planner,
        {
            "execute_tool": "execute_tool",
            "diagnosis": "diagnosis",
            "planner_decision": "planner_decision",
        },
    )

    # After every tool call the planner looks at the new evidence and
    # picks the next step.
    workflow.add_edge("execute_tool", "planner")
    workflow.add_edge("diagnosis", END)
    workflow.add_edge("planner_decision", END)

    return workflow.compile()


complaint_agent = build_graph()


def context_from_metadata(metadata):
    # Without an account we can still filter evidence on whatever the user
    # entered. No feature flags are known, so flag-specific defects won't match.
    if not metadata:
        return None

    product = metadata.get("product")
    version = metadata.get("version")
    return {
        "account_id": None,
        "source": "provided by user",
        "region": metadata.get("region", ""),
        "environment": metadata.get("environment", ""),
        "products": [product] if product else [],
        "api_versions": {product: version} if product and version else {},
        "version": version,
        "feature_flags": [],
    }


def investigate(
    complaint,
    account_id=None,
    metadata=None,
    clarification_answers=None,
    simulate_failure=None,
    max_tool_calls=6,
    max_iterations=10,
):
    metadata = {key: value for key, value in (metadata or {}).items() if value}
    answers = [
        answer for answer in clarification_answers or []
        if str(answer.get("answer", "")).strip()
    ]

    if answers:
        lines = "\n".join(f"Q: {a['question']}\nA: {a['answer']}" for a in answers)
        complaint = f"{complaint}\n\nAdditional details from the customer:\n{lines}"

        # The usual missing piece is the account ID itself.
        if not account_id:
            match = ACCOUNT_PATTERN.search(lines)
            if match:
                account_id = match.group(0).upper()

    request_id = uuid.uuid4().hex[:8]

    initial_state = {
        "request_id": request_id,
        "complaint": complaint,
        "account_id": account_id,
        "metadata": metadata,
        "clarification_answers": answers,
        "simulate_failure": simulate_failure,
        "customer_context": None if account_id else context_from_metadata(metadata),
        "tickets": [],
        "defects": [],
        "documents": [],
        "trace": [],
        "executed_tools": [],
        "status": "investigating",
        "tool_calls": 0,
        "max_tool_calls": max_tool_calls,
        "iteration_count": 0,
        "max_iterations": max_iterations,
        "llm_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }

    logger.info("[%s] investigation started (account=%s)", request_id, account_id)
    start = time.perf_counter()

    result = complaint_agent.invoke(initial_state)

    result["metrics"] = {
        "duration_ms": round((time.perf_counter() - start) * 1000),
        "llm_calls": result.get("llm_calls", 0),
        "input_tokens": result.get("input_tokens", 0),
        "output_tokens": result.get("output_tokens", 0),
        "tool_calls": result.get("tool_calls", 0),
    }

    logger.info(
        "[%s] finished: %s in %sms",
        request_id, result.get("status"), result["metrics"]["duration_ms"],
    )
    return result
