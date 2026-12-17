from langgraph.graph import END, StateGraph

from app.agents.nodes import (
    TOOL_ACTIONS,
    diagnosis_node,
    execute_tool_node,
    planner_decision_node,
    planner_node,
)
from app.agents.state import InvestigationState


def route_after_planner(state):
    action = state.get("next_action")

    if action in TOOL_ACTIONS:
        return "execute_tool"
    if action == "diagnose":
        return "diagnosis"
    return "planner_decision"


def build_graph():
    workflow = StateGraph(InvestigationState)

    workflow.add_node("planner", planner_node)
    workflow.add_node("execute_tool", execute_tool_node)
    workflow.add_node("diagnosis", diagnosis_node)
    workflow.add_node("planner_decision", planner_decision_node)

    workflow.set_entry_point("planner")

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


def investigate(complaint, account_id=None, max_tool_calls=6, max_iterations=10):
    initial_state = {
        "complaint": complaint,
        "account_id": account_id,
        "customer_context": None,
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
    }

    return complaint_agent.invoke(initial_state)
