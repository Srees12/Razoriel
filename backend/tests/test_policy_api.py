import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.money import rupees_to_paise
from app.main import app
from app.models.enums import PolicyDecision
from app.models.transaction import Transaction
from app.schemas.policy import PolicyRequest
from app.services import policy as policy_service
from tests.test_risk_api import a_customer

client = TestClient(app)


def evaluate(customer_id, rupees: int) -> dict:
    response = client.post(
        "/api/policy/evaluate",
        json={"customer_id": str(customer_id), "amount": rupees_to_paise(rupees)},
    )
    assert response.status_code == 200
    return response.json()


def test_a_routine_amount_is_allowed_autonomously(db_session):
    body = evaluate(a_customer(db_session).id, 1_500)

    assert body["decision"] == PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED
    assert body["approval_required"] is False
    assert body["risk"]["risk_level"] == "LOW"


def test_a_large_amount_is_escalated_or_blocked(db_session):
    body = evaluate(a_customer(db_session).id, 20_000)

    assert body["decision"] in {
        PolicyDecision.HUMAN_APPROVAL_REQUIRED,
        PolicyDecision.TRANSACTION_BLOCKED,
    }
    assert body["reason"]


def test_the_risk_score_cannot_be_supplied_by_the_caller(db_session):
    customer = a_customer(db_session)

    response = client.post(
        "/api/policy/evaluate",
        json={
            "customer_id": str(customer.id),
            "amount": rupees_to_paise(20_000),
            "risk_score": 0.0,
            "decision": "AUTONOMOUS_PAYMENT_ALLOWED",
        },
    )

    # Unknown fields are ignored, and the engine scores the transaction itself.
    assert response.status_code == 200
    assert response.json()["decision"] != PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED


def test_an_unknown_customer_returns_404(db_session):
    response = client.post(
        "/api/policy/evaluate",
        json={"customer_id": str(uuid.uuid4()), "amount": rupees_to_paise(100)},
    )

    assert response.status_code == 404


def test_the_verdict_is_written_onto_the_transaction(db_session):
    transaction = db_session.execute(select(Transaction).limit(1)).scalar_one()

    evaluation = policy_service.evaluate(
        db_session,
        PolicyRequest(
            customer_id=transaction.customer_id,
            amount=rupees_to_paise(20_000),
            transaction_id=transaction.id,
        ),
    )
    stored_decision = transaction.policy_decision
    stored_approval = transaction.approval_required
    stored_level = transaction.risk_level
    db_session.rollback()

    assert stored_decision == evaluation.decision
    assert stored_approval == evaluation.approval_required
    assert stored_level == evaluation.risk.risk_level
