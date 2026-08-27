from fastapi import APIRouter, HTTPException

from app.agents.risk import risk_agent
from app.api.routes.products import DbSession
from app.schemas.risk import RiskRequest, RiskResult
from app.services.risk import CustomerUnknown

router = APIRouter(prefix="/risk", tags=["risk"])


@router.post("/assess", response_model=RiskResult)
def assess_risk(request: RiskRequest, session: DbSession) -> RiskResult:
    """Score a proposed transaction. Scoring decides nothing on its own."""
    try:
        result = risk_agent.assess(session, request)
    except CustomerUnknown as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    session.commit()
    return result
