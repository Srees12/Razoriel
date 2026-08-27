from fastapi.testclient import TestClient

from app.core.money import rupees_to_paise
from app.main import app

client = TestClient(app)


def test_rejects_budget_range_that_cannot_match(db_session):
    response = client.get("/api/products", params={"min_price": 200, "max_price": 100})

    assert response.status_code == 422


def test_rejects_oversized_limit(db_session):
    response = client.get("/api/products", params={"limit": 500})

    assert response.status_code == 422


def test_search_returns_ranked_matches_within_budget(db_session):
    response = client.get(
        "/api/products",
        params={
            "category": "running shoes",
            "size": "8",
            "max_price": rupees_to_paise(5_000),
            "limit": 5,
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["results"]
    assert len(body["results"]) <= 5
    assert all(item["list_price"] <= rupees_to_paise(5_000) for item in body["results"])
    assert all("min_acceptable_price" not in item for item in body["results"])


def test_product_detail_and_missing_product(db_session):
    listing = client.get("/api/products", params={"limit": 1}).json()["results"][0]

    found = client.get(f"/api/products/{listing['id']}")
    assert found.status_code == 200
    assert found.json()["name"] == listing["name"]

    missing = client.get("/api/products/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404
