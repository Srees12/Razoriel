"""The Razorpay checkout flow end to end, with Razorpay itself stubbed.

The point of these tests is the seam between a browser and the ledger: a transaction parks
at `PAYMENT_PENDING` while Checkout is open, and only a callback that survives signature,
order and amount checks is allowed to mark it paid.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models.enums import PaymentStatus, TransactionStatus
from app.models.transaction import AgentEvent, Order
from app.services import payment as payment_service
from app.services.gateway import RazorpayTestGateway
from tests.test_payment_api import an_approved_transaction
from tests.test_razorpay_gateway import ORDER_ID, PAYMENT_ID, StubApi, a_payment, signature_for

client = TestClient(app)


@pytest.fixture
def razorpay(monkeypatch) -> StubApi:
    """Point the payment service at a Razorpay gateway backed by the stub API."""
    api = StubApi(payment=a_payment())
    monkeypatch.setattr(payment_service, "get_gateway", lambda: RazorpayTestGateway(api))
    return api


def a_pending_checkout(db_session, razorpay: StubApi) -> tuple[str, dict]:
    transaction_id = an_approved_transaction(db_session)
    body = client.post(f"/api/transactions/{transaction_id}/pay", json={}).json()
    razorpay.payment = a_payment(amount=body["payment"]["amount"])
    return transaction_id, body


def test_a_razorpay_charge_parks_at_checkout_instead_of_claiming_payment(db_session, razorpay):
    transaction_id, body = a_pending_checkout(db_session, razorpay)

    assert body["paid"] is False
    assert body["awaiting_checkout"] is True
    assert body["retryable"] is False
    assert body["payment"]["status"] == PaymentStatus.CREATED
    assert body["payment"]["provider"] == "RAZORPAY_TEST"
    assert body["payment"]["provider_payment_id"] is None
    assert body["checkout"]["provider_order_id"] == ORDER_ID
    assert body["checkout"]["amount"] == body["payment"]["amount"]
    assert client.get(f"/api/transactions/{transaction_id}").json()["status"] == (
        TransactionStatus.PAYMENT_PENDING
    )


def test_a_verified_callback_completes_the_transaction(db_session, razorpay):
    transaction_id, body = a_pending_checkout(db_session, razorpay)

    response = client.post(
        f"/api/transactions/{transaction_id}/pay/confirm",
        json={
            "razorpay_order_id": ORDER_ID,
            "razorpay_payment_id": PAYMENT_ID,
            "razorpay_signature": signature_for(),
        },
    )

    assert response.status_code == 200, response.text
    confirmed = response.json()
    assert confirmed["paid"] is True
    assert confirmed["payment"]["provider_payment_id"] == PAYMENT_ID
    assert confirmed["order"]["amount"] == body["payment"]["amount"]
    assert client.get(f"/api/transactions/{transaction_id}").json()["status"] == (
        TransactionStatus.COMPLETED
    )


def test_a_forged_callback_cannot_complete_or_fail_a_payment(db_session, razorpay):
    transaction_id, _ = a_pending_checkout(db_session, razorpay)

    response = client.post(
        f"/api/transactions/{transaction_id}/pay/confirm",
        json={
            "razorpay_order_id": ORDER_ID,
            "razorpay_payment_id": PAYMENT_ID,
            "razorpay_signature": "0" * 64,
        },
    )

    assert response.status_code == 409, response.text
    # The pending attempt survives untouched, so the real customer can still complete it.
    attempts = client.get(f"/api/transactions/{transaction_id}/payments").json()
    assert [attempt["status"] for attempt in attempts] == [PaymentStatus.CREATED]
    assert client.get(f"/api/transactions/{transaction_id}").json()["status"] == (
        TransactionStatus.PAYMENT_PENDING
    )
    events = db_session.scalars(
        select(AgentEvent.event).where(AgentEvent.transaction_id == transaction_id)
    ).all()
    assert "payment_callback_rejected" in events


def test_a_callback_for_a_smaller_payment_is_refused(db_session, razorpay):
    transaction_id, _ = a_pending_checkout(db_session, razorpay)
    razorpay.payment = a_payment(amount=100)

    response = client.post(
        f"/api/transactions/{transaction_id}/pay/confirm",
        json={
            "razorpay_order_id": ORDER_ID,
            "razorpay_payment_id": PAYMENT_ID,
            "razorpay_signature": signature_for(),
        },
    )

    assert response.status_code == 409, response.text
    assert (
        db_session.execute(
            select(Order).where(Order.transaction_id == transaction_id)
        ).scalar_one_or_none()
        is None
    )


def test_a_callback_for_an_unknown_order_is_refused(db_session, razorpay):
    transaction_id, _ = a_pending_checkout(db_session, razorpay)

    response = client.post(
        f"/api/transactions/{transaction_id}/pay/confirm",
        json={
            "razorpay_order_id": "order_NeverSeen",
            "razorpay_payment_id": PAYMENT_ID,
            "razorpay_signature": signature_for("order_NeverSeen", PAYMENT_ID),
        },
    )

    assert response.status_code == 409, response.text


def test_a_declined_payment_is_recorded_and_retryable(db_session, razorpay):
    transaction_id, body = a_pending_checkout(db_session, razorpay)
    razorpay.payment = a_payment(amount=body["payment"]["amount"], status="failed")

    confirmed = client.post(
        f"/api/transactions/{transaction_id}/pay/confirm",
        json={
            "razorpay_order_id": ORDER_ID,
            "razorpay_payment_id": PAYMENT_ID,
            "razorpay_signature": signature_for(),
        },
    ).json()

    assert confirmed["paid"] is False
    assert confirmed["retryable"] is True
    assert confirmed["payment"]["failure_code"] == "PAYMENT_FAILED"
    assert client.get(f"/api/transactions/{transaction_id}").json()["status"] == (
        TransactionStatus.FAILED
    )


def test_a_completed_transaction_ignores_a_replayed_callback(db_session, razorpay):
    transaction_id, _ = a_pending_checkout(db_session, razorpay)
    callback = {
        "razorpay_order_id": ORDER_ID,
        "razorpay_payment_id": PAYMENT_ID,
        "razorpay_signature": signature_for(),
    }
    first = client.post(f"/api/transactions/{transaction_id}/pay/confirm", json=callback)
    assert first.status_code == 200, first.text

    replay = client.post(f"/api/transactions/{transaction_id}/pay/confirm", json=callback)

    assert replay.status_code == 409, replay.text
    orders = db_session.scalars(select(Order).where(Order.transaction_id == transaction_id)).all()
    assert len(orders) == 1


def test_the_payment_config_never_serves_the_key_secret():
    body = client.get("/api/payments/config").json()

    assert set(body) == {"mode", "key_id", "demo_mode"}
    assert "secret" not in str(body).lower()
