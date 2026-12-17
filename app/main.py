import logging

from fastapi import FastAPI, HTTPException

from app.schemas.request import ComplaintRequest
from app.schemas.response import InvestigationResponse
from app.services.diagnosis import run_investigation


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Northstar Customer Complaint Root-Cause Agent",
    version="1.0.0",
)


@app.get("/health")
def health():
    return {"status": "healthy"}


@app.post("/investigate", response_model=InvestigationResponse)
def investigate_complaint(request: ComplaintRequest):
    try:
        return run_investigation(request)
    except Exception as exc:
        # Log the real error, but don't send internals back to the client.
        logger.exception("Investigation failed")
        raise HTTPException(
            status_code=500,
            detail="Investigation could not be completed.",
        ) from exc
