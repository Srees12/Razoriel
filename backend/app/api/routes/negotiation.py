from fastapi import APIRouter, HTTPException

from app.agents.negotiation import negotiation_agent
from app.api.routes.products import DbSession
from app.schemas.negotiation import NegotiationRequest, NegotiationResult
from app.services.merchant import ProductUnavailable

router = APIRouter(prefix="/negotiation", tags=["negotiation"])


@router.post("/run", response_model=NegotiationResult)
def run_negotiation(request: NegotiationRequest, session: DbSession) -> NegotiationResult:
    """Negotiate a price. Agreeing a price is not the same as being allowed to pay it."""
    try:
        result = negotiation_agent.run(session, request)
    except ProductUnavailable as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    session.commit()
    return result
