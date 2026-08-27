import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import app
from app.models.catalog import Product

client = TestClient(app)


def demo_product(db_session) -> Product:
    return db_session.execute(
        select(Product).where(Product.name == "Velocity Runner X").limit(1)
    ).scalar_one()


def test_quote_endpoint_returns_a_price_without_revealing_the_floor(db_session):
    product = demo_product(db_session)

    response = client.post("/api/merchant/quote", json={"product_id": str(product.id)})

    assert response.status_code == 200
    body = response.json()
    assert body["unit_price"] == product.list_price
    assert product.min_acceptable_price not in body.values()
    assert "floor" not in response.text.lower()


def test_lowball_offer_is_countered_at_or_above_the_floor(db_session):
    product = demo_product(db_session)

    response = client.post(
        "/api/merchant/quote",
        json={"product_id": str(product.id), "offered_unit_price": 100, "round_number": 3},
    )

    body = response.json()
    assert body["decision"] == "COUNTER"
    assert body["unit_price"] >= product.min_acceptable_price


def test_unknown_product_returns_404(db_session):
    response = client.post("/api/merchant/quote", json={"product_id": str(uuid.uuid4())})

    assert response.status_code == 404


def test_invalid_quantity_is_rejected(db_session):
    response = client.post(
        "/api/merchant/quote", json={"product_id": str(uuid.uuid4()), "quantity": 99}
    )

    assert response.status_code == 422
