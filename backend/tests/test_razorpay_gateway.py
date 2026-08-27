"""Razorpay TEST gateway, exercised against a stubbed API.

These tests are about the checks that stand between a browser callback and money being
marked as moved: the signature, the order the payment belongs to, and the amount.
"""

import hashlib
import hmac
import json
import uuid

import httpx
import pytest

from app.models.enums import PaymentProvider
from app.services.gateway import (
    AMOUNT_MISMATCH,
    NO_CHECKOUT,
    ORDER_MISMATCH,
    SIGNATURE_MISMATCH,
    ChargeOutcome,
    ChargeRequest,
    CheckoutConfirmation,
    LocalSimulationGateway,
    RazorpayTestGateway,
)
from app.services.razorpay_client import (
    RazorpayError,
    RazorpayHttpApi,
    RazorpayOrder,
    RazorpayPayment,
    verify_signature,
)

SECRET = "test_secret"
ORDER_ID = "order_TestABC123"
PAYMENT_ID = "pay_TestABC123"


def signature_for(order_id: str = ORDER_ID, payment_id: str = PAYMENT_ID) -> str:
    return hmac.new(
        SECRET.encode(), f"{order_id}|{payment_id}".encode(), hashlib.sha256
    ).hexdigest()


class StubApi:
    """Stands in for Razorpay. Records what it was asked, returns what it was told to."""

    def __init__(
        self,
        *,
        payment: RazorpayPayment | None = None,
        order_error: RazorpayError | None = None,
        fetch_error: RazorpayError | None = None,
    ) -> None:
        self.payment = payment
        self.order_error = order_error
        self.fetch_error = fetch_error
        self.created: list[dict[str, object]] = []
        self.captured: list[str] = []

    def create_order(
        self, *, amount: int, currency: str, receipt: str, notes: dict[str, str]
    ) -> RazorpayOrder:
        if self.order_error is not None:
            raise self.order_error
        self.created.append(
            {"amount": amount, "currency": currency, "receipt": receipt, "notes": notes}
        )
        return RazorpayOrder(id=ORDER_ID, amount=amount, currency=currency, status="created")

    def fetch_payment(self, payment_id: str) -> RazorpayPayment:
        if self.fetch_error is not None:
            raise self.fetch_error
        assert self.payment is not None
        return self.payment

    def capture_payment(self, payment_id: str, *, amount: int, currency: str) -> RazorpayPayment:
        self.captured.append(payment_id)
        assert self.payment is not None
        return RazorpayPayment(
            id=self.payment.id,
            order_id=self.payment.order_id,
            amount=amount,
            currency=currency,
            status="captured",
        )

    def verify_checkout_signature(
        self, *, order_id: str, payment_id: str, signature: str
    ) -> bool:
        return verify_signature(
            secret=SECRET, payload=f"{order_id}|{payment_id}", signature=signature
        )


def a_charge(amount: int = 480_000) -> ChargeRequest:
    return ChargeRequest(
        transaction_id=str(uuid.uuid4()),
        amount=amount,
        currency="INR",
        idempotency_key="txn-abc-attempt-1",
    )


def a_confirmation(
    *, signature: str | None = None, amount: int = 480_000
) -> CheckoutConfirmation:
    return CheckoutConfirmation(
        order_id=ORDER_ID,
        payment_id=PAYMENT_ID,
        signature=signature if signature is not None else signature_for(),
        expected_amount=amount,
        currency="INR",
    )


def a_payment(
    *, amount: int = 480_000, status: str = "captured", order_id: str = ORDER_ID
) -> RazorpayPayment:
    return RazorpayPayment(
        id=PAYMENT_ID, order_id=order_id, amount=amount, currency="INR", status=status
    )


def test_a_charge_creates_an_order_and_waits_for_checkout():
    api = StubApi()

    result = RazorpayTestGateway(api).charge(a_charge())

    assert result.outcome is ChargeOutcome.AWAITING_CHECKOUT
    assert result.provider == PaymentProvider.RAZORPAY_TEST
    assert result.provider_order_id == ORDER_ID
    # No payment id yet: nothing has been paid, and saying otherwise would be a lie.
    assert result.provider_payment_id is None
    assert api.created == [
        {
            "amount": 480_000,
            "currency": "INR",
            "receipt": "txn-abc-attempt-1",
            "notes": {"transaction_id": api.created[0]["notes"]["transaction_id"]},
        }
    ]


def test_the_demo_failure_switch_is_ignored_against_the_real_provider():
    api = StubApi()

    result = RazorpayTestGateway(api).charge(
        ChargeRequest(
            transaction_id=str(uuid.uuid4()),
            amount=480_000,
            currency="INR",
            idempotency_key="k",
            force_failure=True,
        )
    )

    assert result.outcome is ChargeOutcome.AWAITING_CHECKOUT


def test_an_api_error_is_a_payment_failure_not_a_crash():
    api = StubApi(order_error=RazorpayError("BAD_REQUEST_ERROR", "Amount exceeds maximum."))

    result = RazorpayTestGateway(api).charge(a_charge())

    assert result.outcome is ChargeOutcome.FAILED
    assert result.failure_code == "BAD_REQUEST_ERROR"


def test_a_verified_callback_settles_the_payment():
    api = StubApi(payment=a_payment())

    result = RazorpayTestGateway(api).confirm(a_confirmation())

    assert result.succeeded
    assert result.provider_payment_id == PAYMENT_ID
    assert api.captured == []


def test_an_authorized_payment_is_captured_before_it_counts_as_paid():
    api = StubApi(payment=a_payment(status="authorized"))

    result = RazorpayTestGateway(api).confirm(a_confirmation())

    assert result.succeeded
    assert api.captured == [PAYMENT_ID]


def test_a_forged_signature_is_rejected_without_touching_razorpay():
    api = StubApi(payment=a_payment())

    result = RazorpayTestGateway(api).confirm(a_confirmation(signature="deadbeef"))

    assert result.failure_code == SIGNATURE_MISMATCH
    assert api.captured == []


def test_a_payment_for_another_order_is_rejected():
    api = StubApi(payment=a_payment(order_id="order_SomeoneElse"))

    result = RazorpayTestGateway(api).confirm(a_confirmation())

    assert result.failure_code == ORDER_MISMATCH


def test_a_payment_for_the_wrong_amount_is_rejected():
    api = StubApi(payment=a_payment(amount=1_000))

    result = RazorpayTestGateway(api).confirm(a_confirmation())

    assert result.failure_code == AMOUNT_MISMATCH


def test_an_uncaptured_payment_is_not_treated_as_paid():
    api = StubApi(payment=a_payment(status="failed"))

    result = RazorpayTestGateway(api).confirm(a_confirmation())

    assert not result.succeeded
    assert result.failure_code == "PAYMENT_FAILED"


def test_the_simulator_has_no_checkout_to_confirm():
    result = LocalSimulationGateway().confirm(a_confirmation())

    assert result.failure_code == NO_CHECKOUT


def test_the_signature_check_is_exact():
    assert verify_signature(secret=SECRET, payload="a|b", signature=signature_for("a", "b"))
    assert not verify_signature(secret="other", payload="a|b", signature=signature_for("a", "b"))
    assert not verify_signature(secret=SECRET, payload="a|c", signature=signature_for("a", "b"))


def test_the_client_refuses_to_start_without_keys():
    with pytest.raises(RazorpayError):
        RazorpayHttpApi("", "")


def test_the_client_turns_a_razorpay_error_body_into_a_typed_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": {"code": "BAD_REQUEST_ERROR", "description": "amount is invalid"}},
        )

    api = RazorpayHttpApi(
        "rzp_test_key",
        SECRET,
        base_url="https://api.razorpay.test/v1",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(RazorpayError) as error:
        api.create_order(amount=1, currency="INR", receipt="r", notes={})

    assert error.value.code == "BAD_REQUEST_ERROR"
    assert "amount is invalid" in error.value.message


def test_the_client_sends_the_amount_in_paise_and_a_receipt():
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"id": ORDER_ID, "amount": 480_000, "currency": "INR", "status": "created"},
        )

    api = RazorpayHttpApi(
        "rzp_test_key",
        SECRET,
        base_url="https://api.razorpay.test/v1",
        transport=httpx.MockTransport(handler),
    )

    order = api.create_order(
        amount=480_000, currency="INR", receipt="txn-1-attempt-1", notes={"transaction_id": "t"}
    )

    assert order.id == ORDER_ID
    assert seen["amount"] == 480_000
    assert seen["receipt"] == "txn-1-attempt-1"
    assert seen["payment_capture"] == 1
