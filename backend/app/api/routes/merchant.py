from fastapi import APIRouter, HTTPException

from app.agents.merchant import merchant_agent
from app.api.routes.products import DbSession
from app.schemas.quote import Quote, QuoteRequest
from app.services.merchant import ProductUnavailable

router = APIRouter(prefix="/merchant", tags=["merchant agent"])


@router.post("/quote", response_model=Quote)
def request_quote(request: QuoteRequest, session: DbSession) -> Quote:
    """Ask the merchant for a price. Read-only: quoting never reserves stock or money."""
    try:
        return merchant_agent.quote(session, request)
    except ProductUnavailable as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
