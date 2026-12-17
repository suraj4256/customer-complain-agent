import json
import logging
import time

from langchain_openai import ChatOpenAI

from app.agents.confidence import lower_of, normalize_level, rule_confidence
from app.agents.prompts import ANALYSIS_PROMPT, DIAGNOSIS_PROMPT, PLANNER_PROMPT
from app.config import settings
from app.tools.customer_lookup import get_customer_by_id
from app.tools.defect_search import DefectSearchTool
from app.tools.document_search import DocumentSearchTool
from app.tools.ticket_search import TicketSearchTool


logger = logging.getLogger("northstar.agent")

ticket_tool = TicketSearchTool()
defect_tool = DefectSearchTool()
document_tool = DocumentSearchTool()

llm = ChatOpenAI(
    model=settings.OPENAI_MODEL,
    temperature=0,
    api_key=settings.OPENAI_API_KEY,
)

SEARCH_ORDER = ["search_defects", "search_tickets", "search_documents"]
SEARCH_ACTIONS = set(SEARCH_ORDER)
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

ANALYSIS_FIELDS = (
    "symptom",
    "product_area",
    "timing",
    "version",
    "error_details",
    "customer_impact",
    "attempted_fixes",
)

# Used when there's no account to look up, so the agent has nothing to
# match evidence against.
NO_ACCOUNT_QUESTIONS = [
    "Which Northstar product is affected?",
    "What error message or behaviour do you see?",
    "Can you share your account ID and the approximate UTC time it happened?",
]

DEFAULT_INFO_NEEDED = [
    "Exact error message or behaviour",
    "Affected order, checkout session or payment intent ID",
    "Approximate UTC time of the failure",
]

DEFAULT_ESCALATION_DETAILS = [
    "Tenant / account ID",
    "UTC timestamps of the failures",
    "Correlation or request IDs",
    "Product version, region, environment and feature flags",
]


def build_diagnosis(status, **fields):
    # Every outcome has the same keys, so the API and UI never have to
    # check whether a field exists.
    diagnosis = {
        "status": status,
        "likely_cause": None,
        "possible_causes": [],
        "confidence": "none",
        "confidence_reason": None,
        "supporting_evidence": [],
        "contradictory_evidence": [],
        "clarifying_questions": [],
        "recommended_action": None,
        "escalation": None,
        "information_needed": [],
        "rationale": None,
    }
    diagnosis.update(fields)
    return diagnosis


def elapsed_ms(start):
    return round((time.perf_counter() - start) * 1000)


def add_step(state, step, outcome, **details):
    logger.info(
        "[%s] %s -> %s %s",
        state.get("request_id", "-"),
        step,
        outcome,
        {key: details[key] for key in ("action", "source_ids", "error", "duration_ms")
         if key in details},
    )
    return state.get("trace", []) + [{"step": step, "outcome": outcome, **details}]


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


def call_llm(state, prompt):
    """Returns (parsed JSON, step details, state updates for the usage counters)."""

    start = time.perf_counter()
    response = llm.invoke(prompt)
    usage = getattr(response, "usage_metadata", None) or {}

    input_tokens = usage.get("input_tokens", 0)
    output_tokens = usage.get("output_tokens", 0)

    details = {
        "duration_ms": elapsed_ms(start),
        "tokens": input_tokens + output_tokens,
    }
    counters = {
        "llm_calls": state.get("llm_calls", 0) + 1,
        "input_tokens": state.get("input_tokens", 0) + input_tokens,
        "output_tokens": state.get("output_tokens", 0) + output_tokens,
    }
    return parse_json_response(response), details, counters


def as_str_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item not in (None, "")]
    return [str(value)]


def failed_searches(trace):
    return [
        item for item in trace
        if item.get("step") in SEARCH_ACTIONS and item.get("outcome") == "error"
    ]


def next_unused_search(executed):
    for action in SEARCH_ORDER:
        if action not in executed:
            return action
    return "diagnose"


def information_needed(state):
    missing = (state.get("analysis") or {}).get("missing_facts") or []
    return missing[:5] or DEFAULT_INFO_NEEDED


def insufficient_evidence(state, reason):
    return build_diagnosis(
        "abstained",
        likely_cause="Insufficient evidence",
        confidence_reason="No conclusion was reached.",
        recommended_action=(
            "Collect the information listed below and run the investigation again."
        ),
        information_needed=information_needed(state),
        rationale=reason,
    )


def analyze_node(state):
    provided = state.get("metadata") or {}
    prompt = ANALYSIS_PROMPT.format(
        complaint=state["complaint"],
        provided=json.dumps(provided),
    )

    updates = {}
    try:
        raw, details, counters = call_llm(state, prompt)
        updates.update(counters)
        outcome = "success"
    except Exception as exc:
        # Analysis only sharpens the search query, so a failure here
        # shouldn't stop the investigation.
        raw, details, outcome = {}, {"error": str(exc)}, "error"

    if not isinstance(raw, dict):
        raw = {}

    facts = {}
    for field in ANALYSIS_FIELDS:
        item = raw.get(field)
        if isinstance(item, dict) and item.get("value"):
            source = item.get("source")
            facts[field] = {
                "value": str(item["value"]),
                "source": source if source in ("stated", "inferred") else "inferred",
            }
        else:
            facts[field] = {"value": None, "source": "unknown"}

    # What the user typed into the form beats anything the model guessed.
    for key, field in (("product", "product_area"), ("version", "version"),
                       ("region", "region"), ("environment", "environment")):
        if provided.get(key):
            facts[field] = {"value": provided[key], "source": "provided"}

    analysis = {
        "facts": facts,
        "missing_facts": as_str_list(raw.get("missing_facts"))[:5],
        "customer_answers": [
            {**answer, "source": "stated"}
            for answer in state.get("clarification_answers") or []
        ],
    }

    # The complaint stays in the query; the extracted facts push the search
    # towards the right product area and symptom.
    focus = [
        facts[field]["value"]
        for field in ("product_area", "symptom", "error_details")
        if facts[field]["value"]
    ]
    search_query = ". ".join(focus + [state["complaint"]])

    return {
        **updates,
        "analysis": analysis,
        "search_query": search_query,
        "trace": add_step(state, "analyze_complaint", outcome, **details),
    }


def planner_node(state):
    trace = state.get("trace", [])
    executed = state.get("executed_tools", [])
    customer = state.get("customer_context")
    answered = bool(state.get("clarification_answers"))

    tool_calls = state.get("tool_calls", 0)
    iteration = state.get("iteration_count", 0)
    max_tool_calls = state.get("max_tool_calls", 6)
    max_iterations = state.get("max_iterations", 10)

    def stop(action, reason, questions=None, details=None, counters=None):
        return {
            **(counters or {}),
            "next_action": action,
            "action_reason": reason,
            "clarifying_questions": questions or [],
            "iteration_count": iteration + 1,
            "trace": add_step(
                state, "planner", "success",
                action=action, reason=reason, **(details or {}),
            ),
        }

    # These checks run before the LLM because the right answer is fixed and
    # we don't want the model to talk itself into a diagnosis anyway.
    if iteration >= max_iterations:
        return stop("abstain", "Maximum investigation iterations reached.")

    if tool_calls >= max_tool_calls:
        return stop("abstain", "Maximum tool-call limit reached.")

    if not state.get("account_id") and not customer:
        if answered:
            return stop(
                "abstain",
                "Still no account ID or product details after clarification, "
                "so evidence can't be matched to the customer.",
            )
        return stop(
            "ask_clarification",
            "No account ID was given, so evidence can't be checked "
            "against the customer's setup.",
            NO_ACCOUNT_QUESTIONS,
        )

    if "customer_lookup" in executed and not customer:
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
        analysis=json.dumps(state.get("analysis"), default=str),
        customer_context=json.dumps(customer, default=str),
        evidence_summary=json.dumps(evidence_summary, default=str),
        executed_tools=json.dumps(executed),
        tool_errors=json.dumps(tool_errors, default=str),
        remaining_tool_calls=max_tool_calls - tool_calls,
        iteration_count=iteration,
    )

    try:
        plan, details, counters = call_llm(state, prompt)
    except Exception as exc:
        return {
            "next_action": "abstain",
            "action_reason": "Planner failed to produce a valid decision.",
            "error": str(exc),
            "iteration_count": iteration + 1,
            "trace": add_step(state, "planner", "error", error=str(exc)),
        }

    action = plan.get("action")
    reason = plan.get("reason", "")

    if action not in ALLOWED_ACTIONS:
        action = "abstain"
        reason = f"Planner returned an unknown action: {plan.get('action')}"

    # Searches need customer metadata to filter on.
    elif action in SEARCH_ACTIONS and not customer:
        action = "customer_lookup"

    # The context is already known, from the account or from the form.
    elif action == "customer_lookup" and customer:
        action = next_unused_search(executed)
        reason = "Customer context already available."

    # Re-running a tool gives the same results, so move on to diagnosis.
    elif action in executed:
        action = "diagnose"
        reason = "All useful tools have already been used."

    # The planner tends to ask questions before it has looked at all the
    # evidence. Finish the searches first, then let the diagnosis step,
    # which sees everything, decide whether questions are really needed.
    # After one round of answers it never asks again.
    elif action == "ask_clarification" and (customer or answered or state.get("account_id")):
        action = next_unused_search(executed) if customer else "customer_lookup"
        reason = (
            "Checking remaining evidence before asking the customer."
            if action != "diagnose"
            else "All evidence collected; diagnosis decides if questions are needed."
        )

    questions = plan.get("questions", [])
    if not isinstance(questions, list):
        questions = []

    return stop(action, reason, [str(q) for q in questions[:3]], details, counters)


def should_simulate_failure(state, action):
    target = state.get("simulate_failure")
    return settings.ALLOW_FAILURE_SIMULATION and target in (action, "all")


def execute_tool_node(state):
    action = state["next_action"]
    customer = state.get("customer_context")
    query = state.get("search_query") or state.get("complaint", "")

    executed = state.get("executed_tools", [])
    tool_calls = state.get("tool_calls", 0)

    search_tools = {
        "search_tickets": ("tickets", ticket_tool),
        "search_defects": ("defects", defect_tool),
        "search_documents": ("documents", document_tool),
    }

    start = time.perf_counter()
    try:
        if action == "customer_lookup":
            record = get_customer_by_id(state.get("account_id"))
            updates = {"customer_context": record}
            details = {"source_ids": [record["account_id"]]}

        elif action in search_tools:
            key, tool = search_tools[action]
            if should_simulate_failure(state, action):
                raise ConnectionError("Simulated retrieval outage")

            kept, rejected = tool.search_with_report(query, customer, top_k=10)
            updates = {key: state.get(key, []) + kept}
            details = {
                "query": query,
                "document_types": tool.document_types,
                "source_ids": [item.get("source_id") for item in kept],
                "filtered_out": rejected,
            }

        else:
            raise ValueError(f"Unsupported tool action: {action}")

    except Exception as exc:
        # The failure goes into the trace and the planner decides what to do.
        return {
            "executed_tools": executed + [action],
            "tool_calls": tool_calls + 1,
            "trace": add_step(
                state, action, "error",
                error=str(exc), duration_ms=elapsed_ms(start),
            ),
        }

    return {
        **updates,
        "executed_tools": executed + [action],
        "tool_calls": tool_calls + 1,
        "trace": add_step(
            state, action, "success",
            duration_ms=elapsed_ms(start), **details,
        ),
    }


def clean_causes(causes, known_ids):
    cleaned = []
    for item in causes if isinstance(causes, list) else []:
        if not isinstance(item, dict) or not item.get("cause"):
            continue
        likelihood = str(item.get("likelihood", "low")).lower()
        cleaned.append({
            "cause": str(item["cause"]),
            "likelihood": likelihood if likelihood in ("high", "medium", "low") else "low",
            "supporting_ids": [
                i for i in as_str_list(item.get("supporting_ids")) if i in known_ids
            ],
            "contradicting_ids": [
                i for i in as_str_list(item.get("contradicting_ids")) if i in known_ids
            ],
        })
    return cleaned[:3]


def clean_escalation(value):
    if not isinstance(value, dict) or not value.get("team"):
        return None
    return {
        "team": str(value["team"]),
        "when": str(value["when"]) if value.get("when") else None,
        "include": as_str_list(value.get("include")),
    }


def diagnosis_node(state):
    customer = state.get("customer_context") or {}
    answered = bool(state.get("clarification_answers"))

    all_evidence = (
        state.get("tickets", [])
        + state.get("defects", [])
        + state.get("documents", [])
    )

    if not all_evidence:
        reason = "No applicable evidence was retrieved."
        return {
            "status": "abstained",
            "diagnosis": insufficient_evidence(state, reason),
            "trace": add_step(state, "diagnosis", "abstained", details=reason),
        }

    round_note = (
        "The customer has already answered clarification questions. Do not ask "
        "more questions: diagnose, recommend a fix, escalate or abstain."
        if answered
        else "This is the first round, so you may ask clarification questions."
    )

    prompt = DIAGNOSIS_PROMPT.format(
        round_note=round_note,
        analysis=json.dumps(state.get("analysis"), default=str),
        customer_context=json.dumps(customer, default=str),
        complaint=state["complaint"],
        tickets=json.dumps(state.get("tickets", []), default=str),
        defects=json.dumps(state.get("defects", []), default=str),
        documents=json.dumps(state.get("documents", []), default=str),
    )

    try:
        result, details, counters = call_llm(state, prompt)
    except Exception as exc:
        return {
            "status": "abstained",
            "error": f"Diagnosis generation failed: {exc}",
            "diagnosis": insufficient_evidence(state, "Diagnosis generation failed safely."),
            "trace": add_step(state, "diagnosis", "error", error=str(exc)),
        }

    # Drop any citation the model made up. The customer record counts as
    # evidence, so its account ID is allowed too.
    evidence_types = {item.get("source_id"): item.get("document_type") for item in all_evidence}
    if customer.get("account_id"):
        evidence_types[customer["account_id"]] = "customer_record"
    known_ids = set(evidence_types)

    for key in ("supporting_evidence", "contradictory_evidence"):
        cited = result.get(key)
        result[key] = [
            item for item in (cited if isinstance(cited, list) else [])
            if isinstance(item, dict) and item.get("source_id") in known_ids
        ]

    result["possible_causes"] = clean_causes(result.get("possible_causes"), known_ids)
    result["escalation"] = clean_escalation(result.get("escalation"))
    result["clarifying_questions"] = as_str_list(result.get("clarifying_questions"))[:3]
    result["information_needed"] = as_str_list(result.get("information_needed"))

    status = result.pop("status", None)
    if status not in FINAL_STATUSES:
        status = "abstained"

    # The customer already tried a fix and an applicable defect is cited:
    # asking them to repeat it wastes a round, so hand it to a human.
    facts = (state.get("analysis") or {}).get("facts") or {}
    tried_fix = (facts.get("attempted_fixes") or {}).get("source") == "stated"
    cites_defect = any(
        evidence_types.get(item["source_id"]) == "known_defect"
        for item in result["supporting_evidence"]
    )
    if status == "clarification_required" and tried_fix and cites_defect:
        status = "escalated"
        result["information_needed"] = (
            result["clarifying_questions"] + result["information_needed"]
        )
        result["clarifying_questions"] = []
        result["escalation"] = result["escalation"] or {
            "team": "L2 support",
            "when": "Now: the documented workaround did not resolve the issue",
            "include": DEFAULT_ESCALATION_DETAILS,
        }
        result["recommended_action"] = (
            "Escalate: the customer applied the documented workaround and the "
            "problem continues."
        )

    # Only one round of questions, so a follow-up always ends with an answer.
    if status == "clarification_required" and answered:
        status = "abstained"
        result["information_needed"] = (
            result["clarifying_questions"] or result["information_needed"]
        )
        result["clarifying_questions"] = []

    if status == "abstained":
        result["likely_cause"] = "Insufficient evidence"
        result["information_needed"] = result["information_needed"] or information_needed(state)
        result["escalation"] = None
    elif not result.get("likely_cause") and result["possible_causes"]:
        result["likely_cause"] = result["possible_causes"][0]["cause"]

    # The model's own rating can only lower confidence, never raise it
    # above what the cited evidence supports.
    rule_level, rule_reason = rule_confidence(
        status,
        result["supporting_evidence"],
        result["contradictory_evidence"],
        evidence_types,
    )
    model_level = normalize_level(result.get("confidence"))
    confidence = lower_of(model_level, rule_level)

    reason = rule_reason
    if confidence != rule_level:
        reason += f" Lowered to {confidence} by the model's own assessment."
    if result.get("confidence_reason"):
        reason += f" Model: {result['confidence_reason']}"

    result["confidence"] = confidence
    result["confidence_reason"] = reason

    return {
        **counters,
        "status": status,
        "diagnosis": build_diagnosis(status, **result),
        "trace": add_step(
            state, "diagnosis", "success",
            details=f"Diagnosis status: {status}",
            source_ids=[item["source_id"] for item in result["supporting_evidence"]],
            **details,
        ),
    }


def planner_decision_node(state):
    """Ends the run when the planner stops without going through diagnosis."""

    action = state.get("next_action")
    reason = state.get("action_reason")

    if action == "ask_clarification":
        status = "clarification_required"
        diagnosis = build_diagnosis(
            status,
            confidence="low",
            confidence_reason="No diagnosis yet; waiting for the customer's answers.",
            clarifying_questions=state.get("clarifying_questions") or NO_ACCOUNT_QUESTIONS,
            recommended_action="Collect the missing information before diagnosing.",
            rationale=reason,
        )

    elif action == "escalate":
        status = "escalated"
        diagnosis = build_diagnosis(
            status,
            confidence="low",
            confidence_reason="Escalated before a cause could be confirmed.",
            likely_cause="Requires further human investigation.",
            recommended_action="Escalate to L2 support with the details below.",
            escalation={
                "team": "L2 support",
                "when": "Now",
                "include": DEFAULT_ESCALATION_DETAILS,
            },
            rationale=reason,
        )

    else:
        status = "abstained"
        diagnosis = insufficient_evidence(state, reason)

    return {
        "status": status,
        "diagnosis": diagnosis,
        "trace": add_step(state, "finish", status, details=reason),
    }
