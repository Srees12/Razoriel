import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.money import rupees_to_paise
from app.main import app
from app.models.enums import PolicyDecision, TransactionStatus
from app.models.transaction import AgentEvent, Transaction
from tests.test_risk_api import a_customer

client = TestClient(app)


def start(customer_id, text: str, budget: int | None = None) -> dict:
    payload: dict[str, object] = {"customer_id": str(customer_id), "text": text}
    if budget is not None:
        payload["budget_max"] = budget
    response = client.post("/api/transactions", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def test_a_routine_request_runs_end_to_end(db_session):
    body = start(a_customer(db_session).id, "I need running shoes size 8 under ₹5,000")

    assert body["transaction"]["status"] in {
        TransactionStatus.APPROVED,
        TransactionStatus.AWAITING_APPROVAL,
    }
    assert body["negotiation"]["status"] == "AGREED"
    assert body["policy"]["decision"] != PolicyDecision.TRANSACTION_BLOCKED
    assert body["transaction"]["negotiated_amount"] <= rupees_to_paise(5_000)


def test_every_step_is_persisted_as_an_event(db_session):
    body = start(a_customer(db_session).id, "I need running shoes size 8 under ₹5,000")
    transaction_id = uuid.UUID(body["transaction"]["id"])

    events = (
        db_session.execute(
            select(AgentEvent).where(AgentEvent.transaction_id == transaction_id)
        )
        .scalars()
        .all()
    )
    names = [event.event for event in events]

    assert "intent_parsed" in names
    assert "products_discovered" in names
    assert "negotiation_finished" in names
    assert "policy_evaluated" in names
    assert "authorization_resolved" in names


def test_a_vague_request_is_rejected_before_discovery(db_session):
    body = start(a_customer(db_session).id, "buy me something nice")

    assert body["transaction"]["status"] == TransactionStatus.REJECTED
    assert body["negotiation"] is None
    assert body["policy"] is None
    assert body["stopped_because"]


def test_a_high_value_request_is_blocked_by_policy(db_session):
    body = start(a_customer(db_session).id, "I want a laptop under ₹90,000")

    assert body["transaction"]["status"] in {
        TransactionStatus.BLOCKED,
        TransactionStatus.AWAITING_APPROVAL,
        TransactionStatus.REJECTED,
    }
    if body["policy"]:
        assert body["policy"]["decision"] != PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED


def test_a_request_with_no_matching_product_stops_before_negotiation(db_session):
    body = start(a_customer(db_session).id, "I need running shoes size 8 under ₹200")

    assert body["transaction"]["status"] == TransactionStatus.REJECTED
    assert body["intent"] is not None
    assert body["negotiation"] is None
    assert body["policy"] is None


def test_state_survives_a_fresh_read(db_session):
    body = start(a_customer(db_session).id, "I need running shoes size 8 under ₹5,000")

    fetched = client.get(f"/api/transactions/{body['transaction']['id']}")

    assert fetched.status_code == 200
    assert fetched.json()["status"] == body["transaction"]["status"]
    assert len(fetched.json()["events"]) == len(body["transaction"]["events"])


def test_an_escalated_transaction_can_be_approved_by_a_human(db_session):
    # Above the ₹5,000 autonomous limit, below the ₹25,000 hard block: the escalation band.
    body = start(a_customer(db_session).id, "I need a smartwatch under ₹9,000")
    assert body["transaction"]["status"] == TransactionStatus.AWAITING_APPROVAL

    response = client.post(
        f"/api/transactions/{body['transaction']['id']}/decision",
        json={"approved": True, "approver": "test-operator"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == TransactionStatus.APPROVED
    assert response.json()["approval_required"] is False


def test_deciding_a_transaction_that_is_not_awaiting_approval_is_a_conflict(db_session):
    transaction = db_session.execute(
        select(Transaction).where(Transaction.status != TransactionStatus.AWAITING_APPROVAL)
    ).scalars().first()

    response = client.post(
        f"/api/transactions/{transaction.id}/decision", json={"approved": True}
    )

    assert response.status_code == 409


def test_an_unknown_transaction_returns_404(db_session):
    assert client.get(f"/api/transactions/{uuid.uuid4()}").status_code == 404


def test_an_unknown_customer_cannot_start_a_transaction(db_session):
    response = client.post(
        "/api/transactions", json={"customer_id": str(uuid.uuid4()), "text": "shoes under ₹5,000"}
    )

    assert response.status_code == 404
