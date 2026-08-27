import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.money import rupees_to_paise
from app.main import app
from app.models.catalog import Product
from app.models.enums import AgentName
from app.models.transaction import Negotiation, Transaction
from app.schemas.negotiation import NegotiationRequest
from app.services import negotiation as negotiation_service

client = TestClient(app)


def demo_product(db_session) -> Product:
    return db_session.execute(
        select(Product).where(Product.name == "Velocity Runner X").limit(1)
    ).scalar_one()


def test_run_endpoint_agrees_within_budget(db_session):
    product = demo_product(db_session)

    response = client.post(
        "/api/negotiation/run",
        json={"product_id": str(product.id), "budget_max": rupees_to_paise(5_000)},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "AGREED"
    assert product.min_acceptable_price <= body["agreed_unit_price"] <= rupees_to_paise(5_000)
    assert body["rounds_used"] <= body["max_rounds"]


def test_run_endpoint_rejects_an_unknown_product(db_session):
    response = client.post("/api/negotiation/run", json={"product_id": str(uuid.uuid4())})

    assert response.status_code == 404


def test_rounds_are_persisted_against_a_transaction(db_session):
    product = demo_product(db_session)
    transaction = db_session.execute(select(Transaction).limit(1)).scalar_one()
    # A seeded transaction may already carry rounds; only count what this run adds.
    before = db_session.execute(
        select(Negotiation).where(Negotiation.transaction_id == transaction.id)
    ).scalars().all()
    offset = max((row.round_number for row in before), default=0)

    result = negotiation_service.negotiate(
        db_session,
        NegotiationRequest(
            product_id=product.id,
            budget_max=rupees_to_paise(5_000),
            transaction_id=transaction.id,
        ),
    )
    rows = (
        db_session.execute(
            select(Negotiation)
            .where(Negotiation.transaction_id == transaction.id)
            .where(Negotiation.round_number > offset)
        )
        .scalars()
        .all()
    )
    agents = {row.agent for row in rows}
    accepted = sum(1 for row in rows if row.accepted)
    written = len(rows)
    db_session.rollback()

    assert written == result.rounds_used * 2
    assert agents == {AgentName.BUYER_AGENT, AgentName.MERCHANT_AGENT}
    assert accepted == 1
