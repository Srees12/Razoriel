import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.money import rupees_to_paise
from app.main import app
from app.models.catalog import Customer
from app.models.enums import RiskLevel
from app.models.transaction import RiskAssessment, Transaction
from app.schemas.risk import RiskRequest
from app.services import risk as risk_service

client = TestClient(app)


def a_customer(db_session) -> Customer:
    return db_session.execute(
        select(Customer).where(Customer.account_age_days > 200).limit(1)
    ).scalar_one()


def test_assess_endpoint_scores_a_real_customer(db_session):
    customer = a_customer(db_session)

    response = client.post(
        "/api/risk/assess",
        json={"customer_id": str(customer.id), "amount": rupees_to_paise(4_500)},
    )

    assert response.status_code == 200
    body = response.json()
    assert 0 <= body["risk_score"] <= 1
    assert body["risk_level"] in {level.value for level in RiskLevel}
    assert len(body["features"]) == len(
        {feature["name"] for feature in body["features"]}
    )


def test_a_much_larger_amount_scores_higher(db_session):
    customer = a_customer(db_session)

    def assess(rupees: int) -> float:
        response = client.post(
            "/api/risk/assess",
            json={"customer_id": str(customer.id), "amount": rupees_to_paise(rupees)},
        )
        return response.json()["risk_score"]

    assert assess(80_000) > assess(1_000)


def test_an_assessment_is_persisted_against_a_transaction(db_session):
    transaction = db_session.execute(select(Transaction).limit(1)).scalar_one()

    result = risk_service.assess(
        db_session,
        RiskRequest(
            customer_id=transaction.customer_id,
            amount=rupees_to_paise(12_000),
            transaction_id=transaction.id,
        ),
    )
    row = (
        db_session.execute(
            select(RiskAssessment)
            .where(RiskAssessment.transaction_id == transaction.id)
            .order_by(RiskAssessment.created_at.desc())
        )
        .scalars()
        .first()
    )
    stored_score = float(row.risk_score)
    stored_level = row.risk_level
    stored_features = dict(row.features)
    db_session.rollback()

    assert stored_score == result.risk_score
    assert stored_level == result.risk_level
    assert set(stored_features) == set(risk_service.WEIGHTS)


def test_unknown_customer_returns_404(db_session):
    response = client.post(
        "/api/risk/assess", json={"customer_id": str(uuid.uuid4()), "amount": 100}
    )

    assert response.status_code == 404


def test_zero_amount_is_rejected(db_session):
    customer = a_customer(db_session)

    response = client.post(
        "/api/risk/assess", json={"customer_id": str(customer.id), "amount": 0}
    )

    assert response.status_code == 422
