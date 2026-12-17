import json

from langchain_openai import ChatOpenAI

from app.agents.prompts import DIAGNOSIS_PROMPT, PLANNER_PROMPT
from app.config import settings
from app.tools.customer_lookup import get_customer_by_id
from app.tools.defect_search import DefectSearchTool
from app.tools.document_search import DocumentSearchTool
from app.tools.ticket_search import TicketSearchTool


ticket_tool = TicketSearchTool()
defect_tool = DefectSearchTool()
document_tool = DocumentSearchTool()

llm = ChatOpenAI(
    model=settings.OPENAI_MODEL,
    temperature=0,
    api_key=settings.OPENAI_API_KEY,
)

SEARCH_ACTIONS = {"search_tickets", "search_defects", "search_documents"}
TOOL_ACTIONS = {"customer_lookup"} | SEARCH_ACTIONS
ALLOWED_ACTIONS = TOOL_ACTIONS | {
    "diagnose",
    "ask_clarification",
    "escalate",
    "abstain",
}

FINAL_STATUSES = {
    "diagnosed",
    "fix_recommended",
    "clarification_required",
    "escalated",
    "abstained",
}

# Used when there's no account to look up, so the agent has nothing to
# match evidence against.
NO_ACCOUNT_QUESTIONS = [
    "Which Northstar product is affected?",
    "What error message or behaviour do you see?",
    "Can you share your account ID and the approximate UTC time it happened?",
]


def build_diagnosis(status, **fields):
    # Every outcome has the same keys, so the API and UI never have to
    # check whether a field exists.
    diagnosis = {
        "status": status,
        "likely_cause": None,
        "confidence": "none",
        "supporting_evidence": [],
        "contradictory_evidence": [],
        "clarifying_questions": [],
        "recommended_action": None,
        "information_needed": [],
        "rationale": None,
    }
    diagnosis.update(fields)
    return diagnosis


def parse_json_response(response):
    content = response.content

    if isinstance(content, list):
        content = "".join(
            part.get("text", "") if isinstance(part, dict) else str(part)
            for part in content
        )

    content = content.strip()

    # The model sometimes wraps its JSON in a ```json block anyway.
    if content.startswith("```"):
        content = content.split("\n", 1)[1].rsplit("```", 1)[0]

    return json.loads(content)


def failed_searches(trace):
    return [
        item for item in trace
        if item.get("step") in SEARCH_ACTIONS and item.get("outcome") == "error"
    ]


def planner_node(state):
    trace = state.get("trace", [])
    executed = state.get("executed_tools", [])
    tool_calls = state.get("tool_calls", 0)
    iteration = state.get("iteration_count", 0)
    max_tool_calls = state.get("max_tool_calls", 6)
    max_iterations = state.get("max_iterations", 10)

    def stop(action, reason, questions=None):
        return {
            "next_action": action,
            "action_reason": reason,
            "clarifying_questions": questions or [],
            "iteration_count": iteration + 1,
            "trace": trace + [{
                "step": "planner",
                "action": action,
                "reason": reason,
                "outcome": "success",
            }],
        }

    # These checks run before the LLM because the right answer is fixed and
    # we don't want the model to talk itself into a diagnosis anyway.
    if iteration >= max_iterations:
        return stop("abstain", "Maximum investigation iterations reached.")

    if tool_calls >= max_tool_calls:
        return stop("abstain", "Maximum tool-call limit reached.")

    if not state.get("account_id") and not state.get("customer_context"):
        return stop(
            "ask_clarification",
            "No account ID was given, so evidence can't be checked "
            "against the customer's setup.",
            NO_ACCOUNT_QUESTIONS,
        )

    if "customer_lookup" in executed and not state.get("customer_context"):
        return stop(
            "abstain",
            "Customer context could not be retrieved. "
            "Applicability of evidence cannot be validated.",
        )

    if failed_searches(trace):
        return stop(
            "abstain",
            "The evidence search failed, so there is nothing reliable "
            "to base a diagnosis on.",
        )

    evidence_summary = {
        key: [
            {
                "source_id": item.get("source_id"),
                "title": item.get("title"),
                "score": item.get("score"),
            }
            for item in state.get(key, [])
        ]
        for key in ("tickets", "defects", "documents")
    }

    tool_errors = [item for item in trace if item.get("outcome") == "error"]

    prompt = PLANNER_PROMPT.format(
        complaint=state.get("complaint", ""),
        customer_context=json.dumps(state.get("customer_context"), default=str),
        evidence_summary=json.dumps(evidence_summary, default=str),
        executed_tools=json.dumps(executed),
        tool_errors=json.dumps(tool_errors, default=str),
        remaining_tool_calls=max_tool_calls - tool_calls,
        iteration_count=iteration,
    )

    try:
        plan = parse_json_response(llm.invoke(prompt))
    except Exception as exc:
        return {
            "next_action": "abstain",
            "action_reason": "Planner failed to produce a valid decision.",
            "error": str(exc),
            "iteration_count": iteration + 1,
            "trace": trace + [{
                "step": "planner",
                "outcome": "error",
                "error": str(exc),
            }],
        }

    action = plan.get("action")
    reason = plan.get("reason", "")

    if action not in ALLOWED_ACTIONS:
        action = "abstain"
        reason = f"Planner returned an unknown action: {plan.get('action')}"

    # Searches need customer metadata to filter on.
    elif action in SEARCH_ACTIONS and not state.get("customer_context"):
        action = "customer_lookup"

    # Re-running a tool gives the same results, so move on to diagnosis.
    elif action in executed:
        action = "diagnose"
        reason = "All useful tools have already been used."

    # The planner tends to ask questions before it has looked at all the
    # evidence. Finish the searches first, then let the diagnosis step,
    # which sees everything, decide whether questions are really needed.
    elif action == "ask_clarification" and state.get("customer_context"):
        unused = [a for a in ("search_defects", "search_tickets", "search_documents")
                  if a not in executed]
        if unused:
            action = unused[0]
            reason = "Checking remaining evidence before asking the customer."
        else:
            action = "diagnose"
            reason = "All evidence collected; diagnosis decides if questions are needed."

    questions = plan.get("questions", [])
    if not isinstance(questions, list):
        questions = []

    return stop(action, reason, [str(q) for q in questions[:3]])


def execute_tool_node(state):
    action = state["next_action"]
    customer = state.get("customer_context")
    complaint = state.get("complaint", "")

    trace = state.get("trace", [])
    executed = state.get("executed_tools", [])
    tool_calls = state.get("tool_calls", 0)

    search_tools = {
        "search_tickets": ("tickets", ticket_tool),
        "search_defects": ("defects", defect_tool),
        "search_documents": ("documents", document_tool),
    }

    try:
        if action == "customer_lookup":
            result = get_customer_by_id(state.get("account_id"))
            updates = {"customer_context": result}
            result_count = 1

        elif action in search_tools:
            key, tool = search_tools[action]
            result = tool.search(complaint, customer, top_k=10)
            updates = {key: state.get(key, []) + result}
            result_count = len(result)

        else:
            raise ValueError(f"Unsupported tool action: {action}")

    except Exception as exc:
        # The failure goes into the trace and the planner decides what to do.
        return {
            "executed_tools": executed + [action],
            "tool_calls": tool_calls + 1,
            "trace": trace + [{
                "step": action,
                "outcome": "error",
                "error": str(exc),
            }],
        }

    return {
        **updates,
        "executed_tools": executed + [action],
        "tool_calls": tool_calls + 1,
        "trace": trace + [{
            "step": action,
            "outcome": "success",
            "result_count": result_count,
        }],
    }


def diagnosis_node(state):
    trace = state.get("trace", [])
    customer = state.get("customer_context") or {}

    all_evidence = (
        state.get("tickets", [])
        + state.get("defects", [])
        + state.get("documents", [])
    )

    if not all_evidence:
        return {
            "status": "abstained",
            "diagnosis": build_diagnosis(
                "abstained",
                likely_cause="Insufficient evidence",
                recommended_action="Collect more details and investigate again.",
                information_needed=[
                    "Relevant request IDs",
                    "Exact error message and timestamp",
                ],
                rationale="No applicable evidence was retrieved.",
            ),
            "trace": trace + [{
                "step": "diagnosis",
                "outcome": "abstained",
                "details": "No applicable evidence found",
            }],
        }

    prompt = DIAGNOSIS_PROMPT.format(
        customer_context=json.dumps(customer, default=str),
        complaint=state["complaint"],
        tickets=json.dumps(state.get("tickets", []), default=str),
        defects=json.dumps(state.get("defects", []), default=str),
        documents=json.dumps(state.get("documents", []), default=str),
    )

    try:
        result = parse_json_response(llm.invoke(prompt))
    except Exception as exc:
        return {
            "status": "abstained",
            "error": f"Diagnosis generation failed: {exc}",
            "diagnosis": build_diagnosis(
                "abstained",
                likely_cause="Unable to complete diagnosis",
                recommended_action="Retry the investigation after checking the service.",
                rationale="Diagnosis generation failed safely.",
            ),
            "trace": trace + [{
                "step": "diagnosis",
                "outcome": "error",
                "details": str(exc),
            }],
        }

    # Drop any citation the model made up. The customer record counts as
    # evidence, so its account ID is allowed too.
    known_ids = {item.get("source_id") for item in all_evidence}
    if customer.get("account_id"):
        known_ids.add(customer["account_id"])

    for key in ("supporting_evidence", "contradictory_evidence"):
        cited = result.get(key)
        if not isinstance(cited, list):
            cited = []
        result[key] = [
            item for item in cited
            if isinstance(item, dict) and item.get("source_id") in known_ids
        ]

    status = result.get("status")
    if status not in FINAL_STATUSES:
        status = "abstained"

    result.pop("status", None)
    diagnosis = build_diagnosis(status, **result)

    return {
        "status": status,
        "diagnosis": diagnosis,
        "trace": trace + [{
            "step": "diagnosis",
            "outcome": "success",
            "details": f"Diagnosis status: {status}",
        }],
    }


def planner_decision_node(state):
    """Ends the run when the planner stops without going through diagnosis."""

    action = state.get("next_action")
    reason = state.get("action_reason")
    trace = state.get("trace", [])

    if action == "ask_clarification":
        status = "clarification_required"
        diagnosis = build_diagnosis(
            status,
            confidence="low",
            clarifying_questions=state.get("clarifying_questions") or NO_ACCOUNT_QUESTIONS,
            recommended_action="Collect the missing information before diagnosing.",
            rationale=reason,
        )

    elif action == "escalate":
        status = "escalated"
        diagnosis = build_diagnosis(
            status,
            confidence="low",
            likely_cause="Requires further human investigation.",
            recommended_action="Escalate to the engineering on-call team.",
            rationale=reason,
        )

    else:
        status = "abstained"
        diagnosis = build_diagnosis(
            status,
            recommended_action="Insufficient evidence to make a reliable diagnosis.",
            rationale=reason,
        )

    return {
        "status": status,
        "diagnosis": diagnosis,
        "trace": trace + [{
            "step": "finish",
            "outcome": status,
            "details": reason,
        }],
    }
