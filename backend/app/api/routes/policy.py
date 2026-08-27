from fastapi import APIRouter, HTTPException

from app.agents.policy import policy_engine
from app.api.routes.products import DbSession
from app.schemas.policy import PolicyEvaluation, PolicyRequest
from app.services.policy import TransactionUnknown
from app.services.risk import CustomerUnknown

router = APIRouter(prefix="/policy", tags=["policy"])


@router.post("/evaluate", response_model=PolicyEvaluation)
def evaluate_policy(request: PolicyRequest, session: DbSession) -> PolicyEvaluation:
    """Decide whether this payment may proceed, needs a human, or is blocked."""
    try:
        evaluation = policy_engine.evaluate(session, request)
    except (CustomerUnknown, TransactionUnknown) as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    session.commit()
    return evaluation
