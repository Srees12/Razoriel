from fastapi.testclient import TestClient

from app.core.money import rupees_to_paise
from app.main import app
from app.schemas.intent import MAX_REQUEST_CHARS

client = TestClient(app)

DEMO_REQUEST = "I need running shoes, size 8, under ₹5,000."


def test_parse_endpoint_returns_structured_intent(db_session):
    response = client.post("/api/buyer/parse", json={"text": DEMO_REQUEST})

    assert response.status_code == 200
    body = response.json()
    assert body["category"] == "running shoes"
    assert body["max_price"] == rupees_to_paise(5_000)
    assert body["parser"] == "rule_based"


def test_intent_endpoint_discovers_matching_products(db_session):
    response = client.post("/api/buyer/intent", json={"text": DEMO_REQUEST})

    assert response.status_code == 200
    body = response.json()
    assert body["discovery"]["results"]
    assert all(
        item["list_price"] <= rupees_to_paise(5_000) for item in body["discovery"]["results"]
    )


def test_vague_request_returns_no_discovery(db_session):
    response = client.post("/api/buyer/intent", json={"text": "hello"})

    assert response.status_code == 200
    body = response.json()
    assert body["discovery"] is None
    assert body["intent"]["clarification"]


def test_oversized_request_is_rejected(db_session):
    response = client.post("/api/buyer/parse", json={"text": "x" * (MAX_REQUEST_CHARS + 1)})

    assert response.status_code == 422
