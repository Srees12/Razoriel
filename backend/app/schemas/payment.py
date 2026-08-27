from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import OrderStatus, PaymentProvider, PaymentStatus


class PaymentRequest(BaseModel):
    """What a caller may ask for.

    Note what is absent: no amount, no payee, no currency override, no approval flag. The
    amount is the negotiated total already stored on the transaction, so nothing upstream
    — a customer, an agent, or a compromised client — can influence how much moves.
    """

    idempotency_key: str | None = Field(
        default=None,
        max_length=80,
        description="Replaying a key returns the original attempt instead of paying twice",
    )
    simulate_failure: bool = Field(
        default=False,
        description="Demo control: forces the simulated gateway to decline. Demo mode only.",
    )


class PaymentConfirmation(BaseModel):
    """The Razorpay Checkout callback.

    Nothing here is trusted: the signature is re-derived from the key secret, and the
    payment is read back from Razorpay to check it belongs to this order and this amount.
    There is still no amount field, because the amount is not the caller's to state.
    """

    razorpay_order_id: str = Field(max_length=80)
    razorpay_payment_id: str = Field(max_length=80)
    razorpay_signature: str = Field(max_length=256)


class PaymentConfigView(BaseModel):
    """What the browser may know: the mode and the *public* key id. Never the secret."""

    mode: PaymentProvider
    key_id: str
    demo_mode: bool


class CheckoutInstruction(BaseModel):
    """Everything Razorpay Checkout needs, all of it already fixed by the backend."""

    provider_order_id: str
    key_id: str
    amount: int
    amount_display: str
    currency: str


class PaymentAttemptView(BaseModel):
    id: uuid.UUID
    attempt_number: int
    amount: int
    amount_display: str
    currency: str
    status: PaymentStatus
    provider: PaymentProvider
    idempotency_key: str
    provider_order_id: str | None
    provider_payment_id: str | None
    failure_code: str | None
    failure_reason: str | None
    created_at: datetime


class OrderView(BaseModel):
    id: uuid.UUID
    order_number: str
    amount: int
    amount_display: str
    status: OrderStatus
    expected_delivery_days: int


class PaymentResult(BaseModel):
    transaction_id: uuid.UUID
    paid: bool
    payment: PaymentAttemptView
    order: OrderView | None = None
    awaiting_checkout: bool = False
    checkout: CheckoutInstruction | None = None
    attempts_used: int
    attempts_allowed: int
    retryable: bool
    message: str
