"""Payment gateways.

A gateway does one thing: take an already-authorized charge and report what the provider
said. It makes no decisions — it cannot read the policy verdict, cannot change the amount,
and cannot retry itself. That keeps the swap in Phase 11 (Razorpay test keys) a change of
provider, not a change of control flow.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.models.enums import PaymentProvider


@dataclass(frozen=True)
class ChargeRequest:
    transaction_id: str
    amount: int
    currency: str
    idempotency_key: str
    # Demo control, honoured only by the simulator and only in demo mode.
    force_failure: bool = False


@dataclass(frozen=True)
class ChargeResult:
    succeeded: bool
    provider: PaymentProvider
    provider_order_id: str | None = None
    provider_payment_id: str | None = None
    failure_code: str | None = None
    failure_reason: str | None = None


class PaymentGateway(Protocol):
    provider: PaymentProvider

    def charge(self, request: ChargeRequest) -> ChargeResult: ...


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
                succeeded=False,
                provider=self.provider,
                provider_order_id=f"sim_order_{reference}",
                failure_code="SIMULATED_DECLINE",
                failure_reason="Simulated gateway decline requested by demo controls.",
            )
        return ChargeResult(
            succeeded=True,
            provider=self.provider,
            provider_order_id=f"sim_order_{reference}",
            provider_payment_id=f"sim_pay_{reference}",
        )


def get_gateway() -> PaymentGateway:
    """Phase 11 returns a Razorpay test gateway when `payment_mode` is `RAZORPAY_TEST`.

    Until it exists, everything routes to the simulator and is labelled as such —
    simulating while claiming to be Razorpay is the one dishonest thing this codebase
    could do, so a configured key does not change the label.
    """
    return LocalSimulationGateway()
