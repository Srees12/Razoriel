from typing import Annotated

from fastapi import APIRouter, Query

from app.agents.buyer import buyer_agent
from app.api.routes.products import DbSession
from app.schemas.discovery import MAX_RESULTS
from app.schemas.intent import BuyerIntentResponse, BuyerRequest, PurchaseIntent
from app.services import discovery

router = APIRouter(prefix="/buyer", tags=["buyer agent"])


@router.post("/parse", response_model=PurchaseIntent)
def parse_request(request: BuyerRequest, session: DbSession) -> PurchaseIntent:
    """Extract structured intent from a natural-language request. No side effects."""
    return buyer_agent.parse_with_catalogue(session, request.text)


@router.post("/intent", response_model=BuyerIntentResponse)
def parse_and_discover(
    request: BuyerRequest,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=MAX_RESULTS)] = 5,
) -> BuyerIntentResponse:
    """Parse the request and, if it is specific enough, run catalogue discovery."""
    intent = buyer_agent.parse_with_catalogue(session, request.text)
    if not intent.is_actionable:
        return BuyerIntentResponse(intent=intent, discovery=None)
    results = discovery.search_products(session, intent.to_product_query(limit=limit))
    return BuyerIntentResponse(intent=intent, discovery=results)
