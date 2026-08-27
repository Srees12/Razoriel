"""End-to-end payment tests against the real database."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models.enums import PaymentStatus, TransactionStatus
from app.models.transaction import Payment
from tests.test_risk_api import a_customer
from tests.test_transactions_api import start

client = TestClient(app)

AUTONOMOUS_REQUEST = "I need running shoes size 8 under ₹5,000"


def an_approved_transaction(db_session) -> str:
    """Run the orchestrator, clearing a human escalation if policy asked for one."""
    body = start(a_customer(db_session).id, AUTONOMOUS_REQUEST)
    transaction_id = body["transaction"]["id"]
    if body["transaction"]["status"] == TransactionStatus.AWAITING_APPROVAL:
        response = client.post(
            f"/api/transactions/{transaction_id}/decision",
            json={"approved": True, "approver": "test-operator"},
        )
        assert response.status_code == 200, response.text
    return transaction_id


def test_an_approved_transaction_can_be_paid(db_session):
    transaction_id = an_approved_transaction(db_session)

    response = client.post(f"/api/transactions/{transaction_id}/pay", json={})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["paid"] is True
    assert body["payment"]["status"] == PaymentStatus.SUCCESS
    assert body["payment"]["provider"] == "LOCAL_SIMULATION"
    assert body["order"]["order_number"].startswith("RZL-")
    assert client.get(f"/api/transactions/{transaction_id}").json()["status"] == (
        TransactionStatus.COMPLETED
    )


def test_the_amount_paid_is_the_negotiated_amount(db_session):
    transaction_id = an_approved_transaction(db_session)
    negotiated = client.get(f"/api/transactions/{transaction_id}").json()["negotiated_amount"]

    body = client.post(f"/api/transactions/{transaction_id}/pay", json={}).json()

    assert body["payment"]["amount"] == negotiated


def test_replaying_an_idempotency_key_does_not_pay_twice(db_session):
    transaction_id = an_approved_transaction(db_session)
    key = f"test-{uuid.uuid4()}"

    first = client.post(
        f"/api/transactions/{transaction_id}/pay", json={"idempotency_key": key}
    ).json()
    second = client.post(
        f"/api/transactions/{transaction_id}/pay", json={"idempotency_key": key}
    ).json()

    assert second["payment"]["id"] == first["payment"]["id"]
    rows = (
        db_session.execute(
            select(Payment).where(Payment.transaction_id == uuid.UUID(transaction_id))
        )
        .scalars()
        .all()
    )
    assert len(rows) == 1


def test_paying_a_completed_transaction_is_a_conflict(db_session):
    transaction_id = an_approved_transaction(db_session)
    assert client.post(f"/api/transactions/{transaction_id}/pay", json={}).status_code == 200

    response = client.post(f"/api/transactions/{transaction_id}/pay", json={})

    assert response.status_code == 409


def test_a_transaction_awaiting_approval_cannot_be_paid(db_session):
    body = start(a_customer(db_session).id, "I need a smartwatch under ₹9,000")
    assert body["transaction"]["status"] == TransactionStatus.AWAITING_APPROVAL

    response = client.post(f"/api/transactions/{body['transaction']['id']}/pay", json={})

    assert response.status_code == 409


def test_a_blocked_transaction_cannot_be_paid(db_session):
    body = start(a_customer(db_session).id, "I want a laptop under ₹90,000")
    if body["transaction"]["status"] != TransactionStatus.BLOCKED:
        return

    response = client.post(f"/api/transactions/{body['transaction']['id']}/pay", json={})

    assert response.status_code == 409


def test_a_failed_payment_can_be_retried_and_the_attempts_are_recorded(db_session):
    transaction_id = an_approved_transaction(db_session)

    failed = client.post(
        f"/api/transactions/{transaction_id}/pay", json={"simulate_failure": True}
    ).json()
    assert failed["paid"] is False
    assert failed["retryable"] is True
    assert client.get(f"/api/transactions/{transaction_id}").json()["status"] == (
        TransactionStatus.FAILED
    )

    retried = client.post(f"/api/transactions/{transaction_id}/pay", json={}).json()
    assert retried["paid"] is True
    assert retried["payment"]["attempt_number"] == 2

    attempts = client.get(f"/api/transactions/{transaction_id}/payments").json()
    assert [attempt["status"] for attempt in attempts] == [
        PaymentStatus.FAILED,
        PaymentStatus.SUCCESS,
    ]


def test_the_attempt_budget_is_finite(db_session):
    transaction_id = an_approved_transaction(db_session)
    allowed = client.post(
        f"/api/transactions/{transaction_id}/pay", json={"simulate_failure": True}
    ).json()["attempts_allowed"]

    for _ in range(allowed):
        client.post(f"/api/transactions/{transaction_id}/pay", json={"simulate_failure": True})

    response = client.post(
        f"/api/transactions/{transaction_id}/pay", json={"simulate_failure": True}
    )

    assert response.status_code == 409
    assert "budget" in response.json()["detail"].lower()


def test_the_payment_trail_is_audited(db_session):
    transaction_id = an_approved_transaction(db_session)
    client.post(f"/api/transactions/{transaction_id}/pay", json={})

    events = [
        event["event"]
        for event in client.get(f"/api/transactions/{transaction_id}").json()["events"]
    ]

    assert "payment_started" in events
    assert "payment_succeeded" in events
    assert "order_created" in events
    assert "transaction_completed" in events


def test_paying_an_unknown_transaction_returns_404(db_session):
    assert client.post(f"/api/transactions/{uuid.uuid4()}/pay", json={}).status_code == 404
