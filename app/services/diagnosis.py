from app.agents.graph import investigate
from app.schemas.request import ComplaintRequest
from app.schemas.response import Diagnosis, InvestigationResponse


def _as_list(value):
    # The model occasionally returns a single string where a list is expected.
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value]
    return [str(value)]


def run_investigation(request: ComplaintRequest) -> InvestigationResponse:
    state = investigate(
        complaint=request.complaint,
        account_id=request.account_id,
    )

    raw = dict(state.get("diagnosis") or {})
    raw.setdefault("status", state.get("status", "abstained"))
    raw["clarifying_questions"] = _as_list(raw.get("clarifying_questions"))[:3]
    raw["information_needed"] = _as_list(raw.get("information_needed"))

    retrieved = (
        state.get("tickets", [])
        + state.get("defects", [])
        + state.get("documents", [])
    )

    return InvestigationResponse(
        status=raw["status"],
        diagnosis=Diagnosis(**raw),
        customer_context=state.get("customer_context"),
        evidence_ids=[item["source_id"] for item in retrieved if item.get("source_id")],
        trace=state.get("trace", []),
        error=state.get("error"),
    )
