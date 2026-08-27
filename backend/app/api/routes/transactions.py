import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.agents.payment import payment_agent
from app.api.routes.products import DbSession
from app.schemas.payment import (
    PaymentAttemptView,
    PaymentConfirmation,
    PaymentRequest,
    PaymentResult,
)
from app.schemas.transaction import (
    ApprovalDecision,
    TransactionRun,
    TransactionStart,
    TransactionView,
)
from app.services import orchestrator
from app.services import payment as payment_service
from app.services.orchestrator import (
    CustomerNotFound,
    InvalidTransition,
    TransactionNotFound,
)
from app.services.payment import PaymentNotAllowed

router = APIRouter(prefix="/transactions", tags=["transactions"])


@router.post("", response_model=TransactionRun, status_code=201)
def start_transaction(request: TransactionStart, session: DbSession) -> TransactionRun:
    """Run a purchase request as far as policy allows without a human."""
    try:
        run = orchestrator.start(session, request)
    except CustomerNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    session.commit()
    return run


@router.get("", response_model=list[TransactionView])
def list_transactions(
    session: DbSession, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> list[TransactionView]:
    return orchestrator.recent(session, limit)


@router.get("/{transaction_id}", response_model=TransactionView)
def get_transaction(transaction_id: uuid.UUID, session: DbSession) -> TransactionView:
    try:
        return orchestrator.get(session, transaction_id)
    except TransactionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/{transaction_id}/decision", response_model=TransactionView)
def decide_transaction(
    transaction_id: uuid.UUID, decision: ApprovalDecision, session: DbSession
) -> TransactionView:
    """Record a human's approval or rejection of an escalated transaction."""
    try:
        view = orchestrator.decide(session, transaction_id, decision)
    except TransactionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except InvalidTransition as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    session.commit()
    return view


@router.post("/{transaction_id}/pay", response_model=PaymentResult)
def pay_transaction(
    transaction_id: uuid.UUID, request: PaymentRequest, session: DbSession
) -> PaymentResult:
    """Execute the payment policy already authorized. The amount is not a parameter."""
    try:
        result = payment_agent.pay(session, transaction_id, request)
    except TransactionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (PaymentNotAllowed, InvalidTransition) as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    session.commit()
    return result


@router.post("/{transaction_id}/pay/confirm", response_model=PaymentResult)
def confirm_payment(
    transaction_id: uuid.UUID, confirmation: PaymentConfirmation, session: DbSession
) -> PaymentResult:
    """Settle a Razorpay Checkout callback once its signature and amount check out."""
    try:
        result = payment_agent.confirm(session, transaction_id, confirmation)
    except TransactionNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except (PaymentNotAllowed, InvalidTransition) as error:
        # A rejected callback is an audit event worth keeping, so it is committed even
        # though the request fails.
        session.commit()
        raise HTTPException(status_code=409, detail=str(error)) from error
    session.commit()
    return result


@router.get("/{transaction_id}/payments", response_model=list[PaymentAttemptView])
def list_payment_attempts(
    transaction_id: uuid.UUID, session: DbSession
) -> list[PaymentAttemptView]:
    return payment_service.attempts(session, transaction_id)
