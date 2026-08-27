"""Payment gateways.

A gateway does one thing: take an already-authorized charge and report what the provider
said. It makes no decisions — it cannot read the policy verdict, cannot change the amount,
and cannot retry itself. That is what makes swapping the simulator for Razorpay a change
of provider rather than a change of control flow.

The two providers differ in one structural way. The simulator settles immediately; Razorpay
cannot, because money only moves when the cardholder completes Checkout. So a charge has
three possible outcomes, not two, and `AWAITING_CHECKOUT` is a first-class state rather
than a failure to paper over.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.core.config import get_settings
from app.models.enums import PaymentProvider
from app.services.razorpay_client import RazorpayApi, RazorpayError, build_api

SIGNATURE_MISMATCH = "SIGNATURE_MISMATCH"
AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
ORDER_MISMATCH = "ORDER_MISMATCH"
NO_CHECKOUT = "NO_CHECKOUT_IN_SIMULATION"
# Failures the payment service must refuse rather than record: a forged or mismatched
# callback says nothing about the real payment, so it must not be able to fail one.
REJECTED_CALLBACK_CODES = frozenset({SIGNATURE_MISMATCH, AMOUNT_MISMATCH, ORDER_MISMATCH})


class ChargeOutcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    AWAITING_CHECKOUT = "AWAITING_CHECKOUT"


@dataclass(frozen=True)
class ChargeRequest:
    transaction_id: str
    amount: int
    currency: str
    idempotency_key: str
    # Demo control, honoured only by the simulator and only in demo mode.
    force_failure: bool = False


@dataclass(frozen=True)
class CheckoutConfirmation:
    """What comes back from Razorpay Checkout, plus what it has to match."""

    order_id: str
    payment_id: str
    signature: str
    expected_amount: int
    currency: str


@dataclass(frozen=True)
class ChargeResult:
    outcome: ChargeOutcome
    provider: PaymentProvider
    provider_order_id: str | None = None
    provider_payment_id: str | None = None
    failure_code: str | None = None
    failure_reason: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.outcome is ChargeOutcome.SUCCEEDED

    @property
    def awaiting_checkout(self) -> bool:
        return self.outcome is ChargeOutcome.AWAITING_CHECKOUT


class PaymentGateway(Protocol):
    provider: PaymentProvider

    def charge(self, request: ChargeRequest) -> ChargeResult: ...

    def confirm(self, confirmation: CheckoutConfirmation) -> ChargeResult: ...


class LocalSimulationGateway:
    """A stand-in for a provider, and it says so.

    Every identifier it mints is prefixed `sim_` so no simulated payment can ever be
    mistaken for a Razorpay one, in the database or on screen.
    """

    provider = PaymentProvider.LOCAL_SIMULATION

    def charge(self, request: ChargeRequest) -> ChargeResult:
        reference = request.idempotency_key.replace("-", "")[:24]
        if request.force_failure:
            return ChargeResult(
                outcome=ChargeOutcome.FAILED,
                provider=self.provider,
                provider_order_id=f"sim_order_{reference}",
                failure_code="SIMULATED_DECLINE",
                failure_reason="Simulated gateway decline requested by demo controls.",
            )
        return ChargeResult(
            outcome=ChargeOutcome.SUCCEEDED,
            provider=self.provider,
            provider_order_id=f"sim_order_{reference}",
            provider_payment_id=f"sim_pay_{reference}",
        )

    def confirm(self, confirmation: CheckoutConfirmation) -> ChargeResult:
        """There is no checkout to confirm; a simulated charge already settled."""
        return ChargeResult(
            outcome=ChargeOutcome.FAILED,
            provider=self.provider,
            failure_code=NO_CHECKOUT,
            failure_reason="Local simulation settles immediately; there is nothing to confirm.",
        )


class RazorpayTestGateway:
    """Razorpay in TEST mode. Creates the order; settles only on a verified callback."""

    provider = PaymentProvider.RAZORPAY_TEST

    def __init__(self, api: RazorpayApi) -> None:
        self._api = api

    def charge(self, request: ChargeRequest) -> ChargeResult:
        # `simulate_failure` is a simulator control. Honouring it here would mean writing a
        # fake decline against a real provider, so it is ignored.
        try:
            order = self._api.create_order(
                amount=request.amount,
                currency=request.currency,
                receipt=request.idempotency_key,
                notes={"transaction_id": request.transaction_id},
            )
        except RazorpayError as error:
            return ChargeResult(
                outcome=ChargeOutcome.FAILED,
                provider=self.provider,
                failure_code=error.code,
                failure_reason=error.message,
            )
        if order.amount != request.amount or order.currency != request.currency:
            return ChargeResult(
                outcome=ChargeOutcome.FAILED,
                provider=self.provider,
                provider_order_id=order.id,
                failure_code=AMOUNT_MISMATCH,
                failure_reason="Razorpay echoed an order that does not match the charge.",
            )
        return ChargeResult(
            outcome=ChargeOutcome.AWAITING_CHECKOUT,
            provider=self.provider,
            provider_order_id=order.id,
        )

    def confirm(self, confirmation: CheckoutConfirmation) -> ChargeResult:
        if not self._api.verify_checkout_signature(
            order_id=confirmation.order_id,
            payment_id=confirmation.payment_id,
            signature=confirmation.signature,
        ):
            return self._rejected(
                confirmation, SIGNATURE_MISMATCH, "The checkout signature is not valid."
            )
        try:
            payment = self._api.fetch_payment(confirmation.payment_id)
        except RazorpayError as error:
            return ChargeResult(
                outcome=ChargeOutcome.FAILED,
                provider=self.provider,
                provider_order_id=confirmation.order_id,
                provider_payment_id=confirmation.payment_id,
                failure_code=error.code,
                failure_reason=error.message,
            )
        # A valid signature only proves the pair was signed by Razorpay. These checks are
        # what tie it to *this* transaction and *this* amount.
        if payment.order_id != confirmation.order_id:
            return self._rejected(
                confirmation, ORDER_MISMATCH, "The payment belongs to a different order."
            )
        if (
            payment.amount != confirmation.expected_amount
            or payment.currency != confirmation.currency
        ):
            return self._rejected(
                confirmation, AMOUNT_MISMATCH, "The payment amount does not match the order."
            )
        if payment.authorized:
            try:
                payment = self._api.capture_payment(
                    payment.id, amount=confirmation.expected_amount, currency=confirmation.currency
                )
            except RazorpayError as error:
                return ChargeResult(
                    outcome=ChargeOutcome.FAILED,
                    provider=self.provider,
                    provider_order_id=confirmation.order_id,
                    provider_payment_id=payment.id,
                    failure_code=error.code,
                    failure_reason=error.message,
                )
        if not payment.captured:
            return ChargeResult(
                outcome=ChargeOutcome.FAILED,
                provider=self.provider,
                provider_order_id=confirmation.order_id,
                provider_payment_id=payment.id,
                failure_code=payment.error_code or f"PAYMENT_{payment.status.upper()}",
                failure_reason=payment.error_description
                or f"Razorpay reports the payment as {payment.status}.",
            )
        return ChargeResult(
            outcome=ChargeOutcome.SUCCEEDED,
            provider=self.provider,
            provider_order_id=confirmation.order_id,
            provider_payment_id=payment.id,
        )

    def _rejected(
        self, confirmation: CheckoutConfirmation, code: str, reason: str
    ) -> ChargeResult:
        return ChargeResult(
            outcome=ChargeOutcome.FAILED,
            provider=self.provider,
            provider_order_id=confirmation.order_id,
            failure_code=code,
            failure_reason=reason,
        )


def get_gateway() -> PaymentGateway:
    """Razorpay when test keys are configured, the labelled simulator otherwise.

    `payment_mode` is the single source of truth, and it only reports `RAZORPAY_TEST` when
    both keys are present — simulating while claiming to be Razorpay is the one dishonest
    thing this codebase could do.
    """
    if get_settings().payment_mode == "RAZORPAY_TEST":
        return RazorpayTestGateway(build_api())
    return LocalSimulationGateway()
