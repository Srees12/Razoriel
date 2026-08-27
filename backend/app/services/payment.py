"""Payment execution.

This is the only code in Razoriel that moves money, and it is deliberately dull. It reads
the amount from the transaction, checks that the transaction is in a state that policy
already authorized, records the attempt before calling the gateway, and writes down what
happened. It takes no instruction from an agent or a model: there is no argument here that
an LLM could set to make a payment larger, earlier, or repeatable.

Three guarantees:

- **Authorization is a precondition, not a parameter.** Only `APPROVED` (or `FAILED`, for a
  retry) can be paid, and a transaction still flagged `approval_required` is refused.
- **The amount comes from the database.** `negotiated_amount` — what the negotiation
  actually agreed — is what gets charged, and nothing else.
- **Every attempt is idempotent and counted.** The key is unique in PostgreSQL, so a
  replayed request returns the original attempt rather than charging twice, and the
  attempt budget is bounded by policy and clamped in code.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agents.base import record_event
from app.core.config import get_settings
from app.core.money import format_inr
from app.models.enums import (
    AgentName,
    EventStatus,
    OrderStatus,
    PaymentProvider,
    PaymentStatus,
    PolicyDecision,
    TransactionStatus,
)
from app.models.transaction import Order, Payment, Transaction
from app.schemas.payment import (
    CheckoutInstruction,
    OrderView,
    PaymentAttemptView,
    PaymentConfigView,
    PaymentConfirmation,
    PaymentRequest,
    PaymentResult,
)
from app.services import policy_config
from app.services.gateway import (
    REJECTED_CALLBACK_CODES,
    ChargeRequest,
    ChargeResult,
    CheckoutConfirmation,
    PaymentGateway,
    get_gateway,
)
from app.services.orchestrator import (
    TransactionNotFound,
    transition,
)

RETRY_POLICY_KEY = "max_payment_retries"
DEFAULT_MAX_RETRIES = 2
# A `policies` row can lower the retry budget; it cannot raise it past this.
ABSOLUTE_MAX_RETRIES = 3
PAYABLE_FROM = frozenset({TransactionStatus.APPROVED, TransactionStatus.FAILED})
DELIVERY_DAYS = 4


class PaymentNotAllowed(RuntimeError):
    """The transaction is not in a state that authorizes a payment."""


def _max_attempts(session: Session) -> int:
    retries = policy_config.get_count(session, RETRY_POLICY_KEY, DEFAULT_MAX_RETRIES)
    return 1 + max(0, min(retries, ABSOLUTE_MAX_RETRIES))


def _attempt_view(payment: Payment) -> PaymentAttemptView:
    return PaymentAttemptView(
        id=payment.id,
        attempt_number=payment.attempt_number,
        amount=payment.amount,
        amount_display=format_inr(payment.amount),
        currency=payment.currency,
        status=payment.status,
        provider=payment.provider,
        idempotency_key=payment.idempotency_key,
        provider_order_id=payment.provider_order_id,
        provider_payment_id=payment.provider_payment_id,
        failure_code=payment.failure_code,
        failure_reason=payment.failure_reason,
        created_at=payment.created_at,
    )


def _order_view(order: Order) -> OrderView:
    return OrderView(
        id=order.id,
        order_number=order.order_number,
        amount=order.amount,
        amount_display=format_inr(order.amount),
        status=order.status,
        expected_delivery_days=order.expected_delivery_days,
    )


def _existing_attempt(session: Session, key: str) -> Payment | None:
    return session.execute(
        select(Payment).where(Payment.idempotency_key == key)
    ).scalar_one_or_none()


def _order_for(session: Session, transaction_id: uuid.UUID) -> Order | None:
    return session.execute(
        select(Order).where(Order.transaction_id == transaction_id)
    ).scalar_one_or_none()


def _attempts_used(session: Session, transaction_id: uuid.UUID) -> int:
    return int(
        session.execute(
            select(func.count())
            .select_from(Payment)
            .where(Payment.transaction_id == transaction_id)
        ).scalar_one()
    )


def _authorized_amount(transaction: Transaction) -> int:
    """The one number this service will charge."""
    if transaction.policy_decision is None:
        raise PaymentNotAllowed("The transaction has not been through policy validation.")
    if transaction.policy_decision == PolicyDecision.TRANSACTION_BLOCKED:
        raise PaymentNotAllowed("Policy blocked this transaction.")
    if transaction.approval_required:
        raise PaymentNotAllowed("The transaction is still waiting for a human decision.")
    amount = transaction.negotiated_amount
    if amount is None or amount <= 0:
        raise PaymentNotAllowed("The transaction has no negotiated amount to pay.")
    return amount


def _result(
    transaction: Transaction,
    payment: Payment,
    *,
    order: Order | None,
    attempts_used: int,
    attempts_allowed: int,
    message: str,
    checkout: CheckoutInstruction | None = None,
) -> PaymentResult:
    paid = payment.status == PaymentStatus.SUCCESS
    awaiting = payment.status == PaymentStatus.CREATED
    return PaymentResult(
        transaction_id=transaction.id,
        paid=paid,
        payment=_attempt_view(payment),
        order=_order_view(order) if order is not None else None,
        awaiting_checkout=awaiting,
        checkout=checkout,
        attempts_used=attempts_used,
        attempts_allowed=attempts_allowed,
        # An attempt parked at Checkout is not a failure, so it is not something to retry:
        # the customer either completes it or abandons it.
        retryable=not paid and not awaiting and attempts_used < attempts_allowed,
        message=message,
    )


def _checkout_instruction(payment: Payment) -> CheckoutInstruction:
    return CheckoutInstruction(
        provider_order_id=payment.provider_order_id or "",
        key_id=get_settings().razorpay_key_id,
        amount=payment.amount,
        amount_display=format_inr(payment.amount),
        currency=payment.currency,
    )


def _record_failure(
    session: Session,
    transaction: Transaction,
    payment: Payment,
    outcome: ChargeResult,
    attempt_number: int,
) -> None:
    payment.status = PaymentStatus.FAILED
    payment.failure_code = outcome.failure_code
    payment.failure_reason = outcome.failure_reason
    transition(
        session,
        transaction,
        TransactionStatus.FAILED,
        event="payment_failed",
        summary=f"{outcome.failure_code}: {outcome.failure_reason}",
        status=EventStatus.FAILED,
        payload={"attempt": attempt_number, "failure_code": outcome.failure_code},
    )


def _settle(
    session: Session,
    transaction: Transaction,
    payment: Payment,
    gateway: PaymentGateway,
    outcome: ChargeResult,
    attempt_number: int,
) -> Order:
    """Mark the money as moved: PAID, an order, then COMPLETED."""
    payment.status = PaymentStatus.SUCCESS
    payment.provider_payment_id = outcome.provider_payment_id
    amount = payment.amount
    transition(
        session,
        transaction,
        TransactionStatus.PAID,
        event="payment_succeeded",
        summary=f"{format_inr(amount)} paid via {gateway.provider}.",
        payload={"attempt": attempt_number, "provider_payment_id": outcome.provider_payment_id},
    )
    order = Order(
        transaction_id=transaction.id,
        payment_id=payment.id,
        order_number=f"RZL-{str(transaction.id)[:8].upper()}",
        amount=amount,
        status=OrderStatus.CONFIRMED,
        expected_delivery_days=DELIVERY_DAYS,
    )
    session.add(order)
    session.flush()
    record_event(
        session,
        transaction_id=transaction.id,
        agent=AgentName.PAYMENT_AGENT,
        event="order_created",
        summary=f"Order {order.order_number} confirmed.",
        payload={"order_number": order.order_number},
    )
    transition(
        session,
        transaction,
        TransactionStatus.COMPLETED,
        event="transaction_completed",
        summary=f"Transaction completed for {format_inr(amount)}.",
    )
    return order


def pay(session: Session, transaction_id: uuid.UUID, request: PaymentRequest) -> PaymentResult:
    transaction = session.get(Transaction, transaction_id)
    if transaction is None:
        raise TransactionNotFound("Transaction not found.")

    attempts_allowed = _max_attempts(session)
    attempts_used = _attempts_used(session, transaction.id)

    # Replay is checked before the state guard, because the state after a successful first
    # call is exactly the state that would reject the retry. A duplicated request must be
    # answered with the original attempt, not a 409.
    if request.idempotency_key is not None:
        replayed = _existing_attempt(session, request.idempotency_key)
        if replayed is not None:
            return _result(
                transaction,
                replayed,
                order=_order_for(session, transaction.id),
                attempts_used=attempts_used,
                attempts_allowed=attempts_allowed,
                message="Idempotency key already used; returning the original attempt.",
            )

    if transaction.status not in PAYABLE_FROM:
        raise PaymentNotAllowed(f"{transaction.status} cannot be paid.")
    amount = _authorized_amount(transaction)

    attempt_number = attempts_used + 1
    key = request.idempotency_key or f"txn-{transaction.id}-attempt-{attempt_number}"

    if attempts_used >= attempts_allowed:
        raise PaymentNotAllowed(
            f"Attempt budget exhausted: {attempts_used} of {attempts_allowed} used."
        )

    gateway = get_gateway()
    transition(
        session,
        transaction,
        TransactionStatus.PAYMENT_PENDING,
        event="payment_started",
        summary=f"Attempt {attempt_number} of {attempts_allowed} for {format_inr(amount)}.",
        status=EventStatus.STARTED,
        payload={"attempt": attempt_number, "provider": gateway.provider},
    )

    payment = Payment(
        transaction_id=transaction.id,
        attempt_number=attempt_number,
        amount=amount,
        currency=transaction.currency,
        status=PaymentStatus.PENDING,
        provider=gateway.provider,
        idempotency_key=key,
    )
    session.add(payment)
    # The unique constraint on the key is the real guard; flushing here means a concurrent
    # duplicate fails now, before the gateway is called.
    session.flush()

    outcome = gateway.charge(
        ChargeRequest(
            transaction_id=str(transaction.id),
            amount=amount,
            currency=transaction.currency,
            idempotency_key=key,
            # Outside demo mode the flag is ignored, so a client cannot script failures.
            force_failure=request.simulate_failure and get_settings().demo_mode,
        )
    )
    payment.provider_order_id = outcome.provider_order_id
    payment.provider_payment_id = outcome.provider_payment_id

    if outcome.awaiting_checkout:
        # Razorpay has an order but no money yet. The transaction stays PAYMENT_PENDING
        # until a signed callback proves the customer actually paid.
        payment.status = PaymentStatus.CREATED
        record_event(
            session,
            transaction_id=transaction.id,
            agent=AgentName.PAYMENT_AGENT,
            event="payment_awaiting_checkout",
            summary=f"Razorpay order created for {format_inr(amount)}.",
            payload={"attempt": attempt_number, "provider_order_id": outcome.provider_order_id},
        )
        return _result(
            transaction,
            payment,
            order=None,
            attempts_used=attempt_number,
            attempts_allowed=attempts_allowed,
            checkout=_checkout_instruction(payment),
            message="Razorpay order created; awaiting checkout completion.",
        )

    if not outcome.succeeded:
        _record_failure(session, transaction, payment, outcome, attempt_number)
        return _result(
            transaction,
            payment,
            order=None,
            attempts_used=attempt_number,
            attempts_allowed=attempts_allowed,
            message=outcome.failure_reason or "The payment was declined.",
        )

    order = _settle(session, transaction, payment, gateway, outcome, attempt_number)
    return _result(
        transaction,
        payment,
        order=order,
        attempts_used=attempt_number,
        attempts_allowed=attempts_allowed,
        message=f"Paid {format_inr(amount)} via {gateway.provider}.",
    )


def confirm(
    session: Session, transaction_id: uuid.UUID, confirmation: PaymentConfirmation
) -> PaymentResult:
    """Settle an attempt parked at Razorpay Checkout, if the callback can be proved.

    The callback arrives from a browser, so it is a claim rather than a fact: the signature
    is re-derived from the key secret, and the payment is read back from Razorpay and
    matched against the order and the amount already recorded. A callback that fails those
    checks is refused outright rather than recorded as a failure — anyone can post one, and
    a forgery must not be able to kill a genuine pending payment.
    """
    transaction = session.get(Transaction, transaction_id)
    if transaction is None:
        raise TransactionNotFound("Transaction not found.")
    if transaction.status != TransactionStatus.PAYMENT_PENDING:
        raise PaymentNotAllowed(f"{transaction.status} has no payment awaiting checkout.")
    _authorized_amount(transaction)

    payment = (
        session.execute(
            select(Payment)
            .where(Payment.transaction_id == transaction.id)
            .where(Payment.status == PaymentStatus.CREATED)
            .where(Payment.provider_order_id == confirmation.razorpay_order_id)
            .order_by(Payment.attempt_number.desc())
        )
        .scalars()
        .first()
    )
    if payment is None:
        raise PaymentNotAllowed("No payment attempt is awaiting checkout for that order.")

    attempts_allowed = _max_attempts(session)
    attempts_used = _attempts_used(session, transaction.id)
    gateway = get_gateway()
    outcome = gateway.confirm(
        CheckoutConfirmation(
            order_id=confirmation.razorpay_order_id,
            payment_id=confirmation.razorpay_payment_id,
            signature=confirmation.razorpay_signature,
            expected_amount=payment.amount,
            currency=payment.currency,
        )
    )

    if outcome.failure_code in REJECTED_CALLBACK_CODES:
        record_event(
            session,
            transaction_id=transaction.id,
            agent=AgentName.PAYMENT_AGENT,
            event="payment_callback_rejected",
            summary=f"{outcome.failure_code}: {outcome.failure_reason}",
            status=EventStatus.FAILED,
            payload={"failure_code": outcome.failure_code},
        )
        raise PaymentNotAllowed(outcome.failure_reason or "The checkout callback was rejected.")

    if not outcome.succeeded:
        _record_failure(session, transaction, payment, outcome, payment.attempt_number)
        return _result(
            transaction,
            payment,
            order=None,
            attempts_used=attempts_used,
            attempts_allowed=attempts_allowed,
            message=outcome.failure_reason or "The payment was declined.",
        )

    order = _settle(session, transaction, payment, gateway, outcome, payment.attempt_number)
    return _result(
        transaction,
        payment,
        order=order,
        attempts_used=attempts_used,
        attempts_allowed=attempts_allowed,
        message=f"Paid {format_inr(payment.amount)} via {gateway.provider}.",
    )


def config() -> PaymentConfigView:
    settings = get_settings()
    return PaymentConfigView(
        mode=PaymentProvider(settings.payment_mode),
        # The key id is the public half of the pair — Checkout needs it in the browser.
        # The secret never leaves `razorpay_client`.
        key_id=settings.razorpay_key_id,
        demo_mode=settings.demo_mode,
    )


def attempts(session: Session, transaction_id: uuid.UUID) -> list[PaymentAttemptView]:
    rows = (
        session.execute(
            select(Payment)
            .where(Payment.transaction_id == transaction_id)
            .order_by(Payment.attempt_number)
        )
        .scalars()
        .all()
    )
    return [_attempt_view(row) for row in rows]
