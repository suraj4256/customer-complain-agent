from app.agents.graph import investigate
from app.schemas.request import ComplaintRequest
from app.schemas.response import Diagnosis, InvestigationResponse


def run_investigation(request: ComplaintRequest) -> InvestigationResponse:
    state = investigate(
        complaint=request.complaint,
        account_id=request.account_id,
        metadata=request.metadata(),
        clarification_answers=[a.model_dump() for a in request.clarification_answers],
        simulate_failure=request.simulate_failure,
    )

    raw = dict(state.get("diagnosis") or {})
    raw.setdefault("status", state.get("status", "abstained"))

    retrieved = (
        state.get("tickets", [])
        + state.get("defects", [])
        + state.get("documents", [])
    )

    return InvestigationResponse(
        request_id=state.get("request_id"),
        status=raw["status"],
        diagnosis=Diagnosis(**raw),
        analysis=state.get("analysis") or {},
        customer_context=state.get("customer_context"),
        evidence_ids=[item["source_id"] for item in retrieved if item.get("source_id")],
        trace=state.get("trace", []),
        metrics=state.get("metrics") or {},
        error=state.get("error"),
    )
