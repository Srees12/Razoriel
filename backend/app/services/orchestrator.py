"""The transaction orchestrator.

One place owns the workflow, and it owns it as data: every step writes the new status to
the `transactions` row and an entry to `agent_events` before the next step runs, so the
progress of a purchase is a database fact rather than something held in memory. A restart
loses nothing but the in-flight call.

Status changes go through `transition`, which refuses any move not in `TRANSITIONS`. That
is what stops a step from jumping the queue — nothing can reach `APPROVED` without having
passed through policy validation, whatever a caller asks for.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.agents.base import record_event, timed
from app.agents.buyer import buyer_agent
from app.agents.negotiation import negotiation_agent
from app.agents.policy import policy_engine
from app.core.money import format_inr
from app.models.catalog import Customer
from app.models.enums import (
    AgentName,
    EventStatus,
    PolicyDecision,
    TransactionStatus,
)
from app.models.transaction import Transaction
from app.schemas.intent import PurchaseIntent
from app.schemas.negotiation import NegotiationRequest, NegotiationResult, NegotiationStatus
from app.schemas.policy import PolicyEvaluation, PolicyRequest
from app.schemas.transaction import (
    ApprovalDecision,
    TransactionEvent,
    TransactionRun,
    TransactionStart,
    TransactionView,
)
from app.services import discovery

TRANSITIONS: dict[TransactionStatus, frozenset[TransactionStatus]] = {
    TransactionStatus.CREATED: frozenset(
        {TransactionStatus.PARSING, TransactionStatus.CANCELLED}
    ),
    TransactionStatus.PARSING: frozenset(
        {TransactionStatus.DISCOVERING, TransactionStatus.REJECTED}
    ),
    TransactionStatus.DISCOVERING: frozenset(
        {TransactionStatus.NEGOTIATING, TransactionStatus.REJECTED}
    ),
    TransactionStatus.NEGOTIATING: frozenset(
        {TransactionStatus.RISK_ASSESSMENT, TransactionStatus.REJECTED}
    ),
    TransactionStatus.RISK_ASSESSMENT: frozenset({TransactionStatus.POLICY_VALIDATION}),
    TransactionStatus.POLICY_VALIDATION: frozenset(
        {
            TransactionStatus.APPROVED,
            TransactionStatus.AWAITING_APPROVAL,
            TransactionStatus.BLOCKED,
        }
    ),
    TransactionStatus.AWAITING_APPROVAL: frozenset(
        {
            TransactionStatus.APPROVED,
            TransactionStatus.REJECTED,
            TransactionStatus.CANCELLED,
        }
    ),
    # Payment states are wired up in Phase 10; the transitions are declared here so the
    # machine has one definition rather than two.
    TransactionStatus.APPROVED: frozenset(
        {TransactionStatus.PAYMENT_PENDING, TransactionStatus.CANCELLED}
    ),
    TransactionStatus.PAYMENT_PENDING: frozenset(
        {TransactionStatus.PAID, TransactionStatus.FAILED}
    ),
    TransactionStatus.PAID: frozenset({TransactionStatus.COMPLETED}),
    TransactionStatus.FAILED: frozenset(
        {TransactionStatus.PAYMENT_PENDING, TransactionStatus.CANCELLED}
    ),
    TransactionStatus.REJECTED: frozenset(),
    TransactionStatus.BLOCKED: frozenset(),
    TransactionStatus.CANCELLED: frozenset(),
    TransactionStatus.COMPLETED: frozenset(),
}

TERMINAL = frozenset(
    {
        TransactionStatus.REJECTED,
        TransactionStatus.BLOCKED,
        TransactionStatus.CANCELLED,
        TransactionStatus.COMPLETED,
    }
)

DISCOVERY_LIMIT = 5


class InvalidTransition(RuntimeError):
    pass


class TransactionNotFound(LookupError):
    pass


class CustomerNotFound(LookupError):
    pass


def transition(
    session: Session,
    transaction: Transaction,
    to: TransactionStatus,
    *,
    event: str,
    summary: str,
    status: EventStatus = EventStatus.SUCCESS,
    latency_ms: int | None = None,
    payload: dict[str, object] | None = None,
) -> None:
    current = TransactionStatus(transaction.status)
    if to not in TRANSITIONS[current]:
        raise InvalidTransition(f"{current} cannot move to {to}.")
    transaction.status = to
    record_event(
        session,
        transaction_id=transaction.id,
        agent=AgentName.ORCHESTRATOR,
        event=event,
        summary=summary,
        status=status,
        latency_ms=latency_ms,
        payload=payload or {},
    )
    session.flush()


def _view(transaction: Transaction) -> TransactionView:
    amount = transaction.negotiated_amount or transaction.original_amount
    return TransactionView(
        id=transaction.id,
        customer_id=transaction.customer_id,
        merchant_id=transaction.merchant_id,
        product_id=transaction.product_id,
        status=transaction.status,
        request_text=transaction.request_text,
        original_amount=transaction.original_amount,
        negotiated_amount=transaction.negotiated_amount,
        amount_display=format_inr(amount) if amount is not None else None,
        budget_max=transaction.budget_max,
        risk_score=float(transaction.risk_score) if transaction.risk_score is not None else None,
        risk_level=transaction.risk_level,
        policy_decision=transaction.policy_decision,
        approval_required=transaction.approval_required,
        created_at=transaction.created_at,
        events=[
            TransactionEvent(
                agent=entry.agent,
                event=entry.event,
                summary=entry.summary,
                status=entry.status,
                created_at=entry.created_at,
            )
            for entry in sorted(transaction.events, key=lambda item: item.created_at)
        ],
    )


def _stop(
    session: Session,
    transaction: Transaction,
    *,
    event: str,
    summary: str,
    intent: PurchaseIntent | None = None,
    negotiation: NegotiationResult | None = None,
    policy: PolicyEvaluation | None = None,
) -> TransactionRun:
    transition(
        session,
        transaction,
        TransactionStatus.REJECTED,
        event=event,
        summary=summary,
        status=EventStatus.BLOCKED,
    )
    return TransactionRun(
        transaction=_view(transaction),
        intent=intent,
        negotiation=negotiation,
        policy=policy,
        stopped_because=summary,
    )


def start(session: Session, request: TransactionStart) -> TransactionRun:
    if session.get(Customer, request.customer_id) is None:
        raise CustomerNotFound("Customer not found.")

    transaction = Transaction(
        customer_id=request.customer_id,
        request_text=request.text,
        budget_max=request.budget_max,
        status=TransactionStatus.CREATED,
    )
    session.add(transaction)
    session.flush()
    record_event(
        session,
        transaction_id=transaction.id,
        agent=AgentName.ORCHESTRATOR,
        event="transaction_created",
        summary="Transaction opened from a customer request.",
    )
    return _run(session, transaction, request)


def _run(session: Session, transaction: Transaction, request: TransactionStart) -> TransactionRun:
    # 1. Intent.
    with timed() as clock:
        intent = buyer_agent.parse_with_catalogue(session, request.text)
    transaction.requirements = intent.model_dump(mode="json")
    transition(
        session,
        transaction,
        TransactionStatus.PARSING,
        event="intent_parsed",
        summary=f"Parsed intent ({intent.parser}), confidence {intent.confidence}.",
        latency_ms=clock.elapsed_ms,
        payload={"category": intent.category, "max_price": intent.max_price},
    )
    if not intent.is_actionable:
        return _stop(
            session,
            transaction,
            event="intent_unclear",
            summary=intent.clarification or "The request was too vague to act on.",
            intent=intent,
        )

    # 2. Discovery.
    budget = request.budget_max or intent.max_price
    query = intent.to_product_query(limit=DISCOVERY_LIMIT)
    if budget is not None:
        query = query.model_copy(update={"max_price": budget})
    with timed() as clock:
        results = discovery.search_products(session, query)
    transition(
        session,
        transaction,
        TransactionStatus.DISCOVERING,
        event="products_discovered",
        summary=f"{len(results.results)} of {results.total_candidates} candidates matched.",
        latency_ms=clock.elapsed_ms,
    )
    if not results.results:
        return _stop(
            session,
            transaction,
            event="no_products",
            summary="No product in the catalogue matched the request.",
            intent=intent,
        )

    match = results.results[0]
    transaction.product_id = match.id
    transaction.merchant_id = match.merchant.id
    transaction.original_amount = match.list_price * intent.quantity
    transaction.budget_max = budget

    # 3. Negotiation.
    with timed() as clock:
        negotiation = negotiation_agent.run(
            session,
            NegotiationRequest(
                product_id=match.id,
                quantity=intent.quantity,
                budget_max=budget,
                transaction_id=transaction.id,
            ),
        )
    transition(
        session,
        transaction,
        TransactionStatus.NEGOTIATING,
        event="negotiation_finished",
        summary=f"{negotiation.status} after {negotiation.rounds_used} round(s).",
        latency_ms=clock.elapsed_ms,
        payload={"status": negotiation.status, "agreed_total": negotiation.agreed_total},
    )
    if negotiation.status is not NegotiationStatus.AGREED or negotiation.agreed_total is None:
        return _stop(
            session,
            transaction,
            event="negotiation_failed",
            summary=negotiation.reason,
            intent=intent,
            negotiation=negotiation,
        )
    transaction.negotiated_amount = negotiation.agreed_total

    # 4. Risk and policy. The policy engine runs the risk assessment itself, so the two
    # statuses bracket a single call rather than two independently supplied verdicts.
    transition(
        session,
        transaction,
        TransactionStatus.RISK_ASSESSMENT,
        event="risk_started",
        summary=f"Assessing {format_inr(negotiation.agreed_total)}.",
    )
    with timed() as clock:
        policy = policy_engine.evaluate(
            session,
            PolicyRequest(
                customer_id=transaction.customer_id,
                amount=negotiation.agreed_total,
                merchant_id=transaction.merchant_id,
                transaction_id=transaction.id,
            ),
        )
    transition(
        session,
        transaction,
        TransactionStatus.POLICY_VALIDATION,
        event="policy_evaluated",
        summary=f"{policy.decision}: {policy.reason}",
        latency_ms=clock.elapsed_ms,
        payload={"risk_score": policy.risk.risk_score, "decision": policy.decision},
    )

    # 5. Authorization. The orchestrator does not decide; it applies the verdict.
    outcome = {
        PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED: TransactionStatus.APPROVED,
        PolicyDecision.HUMAN_APPROVAL_REQUIRED: TransactionStatus.AWAITING_APPROVAL,
        PolicyDecision.TRANSACTION_BLOCKED: TransactionStatus.BLOCKED,
    }[policy.decision]
    transition(
        session,
        transaction,
        outcome,
        event="authorization_resolved",
        summary=policy.reason,
        status=(
            EventStatus.BLOCKED
            if outcome is TransactionStatus.BLOCKED
            else EventStatus.ESCALATED
            if outcome is TransactionStatus.AWAITING_APPROVAL
            else EventStatus.SUCCESS
        ),
    )
    return TransactionRun(
        transaction=_view(transaction),
        intent=intent,
        negotiation=negotiation,
        policy=policy,
        stopped_because=(
            "Approved for autonomous payment."
            if outcome is TransactionStatus.APPROVED
            else "Waiting for a human decision."
            if outcome is TransactionStatus.AWAITING_APPROVAL
            else policy.reason
        ),
    )


def _load(session: Session, transaction_id: uuid.UUID) -> Transaction:
    transaction = session.execute(
        select(Transaction)
        .options(selectinload(Transaction.events))
        .where(Transaction.id == transaction_id)
    ).scalar_one_or_none()
    if transaction is None:
        raise TransactionNotFound("Transaction not found.")
    return transaction


def get(session: Session, transaction_id: uuid.UUID) -> TransactionView:
    return _view(_load(session, transaction_id))


def decide(
    session: Session, transaction_id: uuid.UUID, decision: ApprovalDecision
) -> TransactionView:
    """Apply a human's approval or rejection.

    A human can only resolve what policy escalated to them. Approval does not re-open a
    blocked transaction, and it never revisits the policy verdict.
    """
    transaction = _load(session, transaction_id)
    # `!=`, not `is not`: a status read back from the database is a plain string until
    # something coerces it, and StrEnum compares equal to its value either way.
    if transaction.status != TransactionStatus.AWAITING_APPROVAL:
        raise InvalidTransition(f"{transaction.status} is not awaiting approval.")

    target = TransactionStatus.APPROVED if decision.approved else TransactionStatus.REJECTED
    transaction.approval_required = False
    transition(
        session,
        transaction,
        target,
        event="human_decision",
        summary=f"{decision.approver} {'approved' if decision.approved else 'rejected'} "
        f"the transaction. {decision.note}".strip(),
        status=EventStatus.SUCCESS if decision.approved else EventStatus.BLOCKED,
    )
    return _view(transaction)


def recent(session: Session, limit: int = 20) -> list[TransactionView]:
    transactions = (
        session.execute(
            select(Transaction)
            .options(selectinload(Transaction.events))
            .order_by(Transaction.created_at.desc())
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return [_view(transaction) for transaction in transactions]
