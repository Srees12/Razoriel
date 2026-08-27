import pytest

from app.core.money import rupees_to_paise
from app.schemas.discovery import ProductQuery
from app.services import discovery

BUDGET_5K = rupees_to_paise(5_000)


def test_min_price_above_max_price_is_rejected():
    with pytest.raises(ValueError):
        ProductQuery(min_price=200, max_price=100).validated()


def test_keywords_are_bounded():
    with pytest.raises(ValueError):
        ProductQuery(keywords=[str(index) for index in range(9)])


def test_demo_query_finds_the_scripted_shoe(db_session):
    result = discovery.search_products(
        db_session,
        ProductQuery(category="running shoes", size="8", max_price=BUDGET_5K, limit=5),
    )
    names = [match.name for match in result.results]
    assert "Velocity Runner X" in names
    assert result.total_candidates >= len(result.results)


def test_budget_cap_is_enforced(db_session):
    result = discovery.search_products(
        db_session, ProductQuery(category="running shoes", max_price=BUDGET_5K, limit=20)
    )
    assert result.results
    assert all(match.list_price <= BUDGET_5K for match in result.results)


def test_results_exclude_out_of_stock_and_offline_merchants(db_session):
    result = discovery.search_products(db_session, ProductQuery(limit=20))
    assert result.results
    assert all(match.stock_quantity > 0 for match in result.results)
    assert all(match.merchant.is_online for match in result.results)


def test_negotiation_floor_is_never_exposed(db_session):
    result = discovery.search_products(db_session, ProductQuery(limit=5))
    assert result.results
    payload = result.results[0].model_dump()
    assert "min_acceptable_price" not in payload


def test_search_is_deterministic(db_session):
    query = ProductQuery(category="running shoes", max_price=BUDGET_5K, limit=5)
    first = discovery.search_products(db_session, query)
    second = discovery.search_products(db_session, query)
    assert [match.id for match in first.results] == [match.id for match in second.results]
    assert [match.match_score for match in first.results] == [
        match.match_score for match in second.results
    ]


def test_results_are_ranked_by_descending_score(db_session):
    result = discovery.search_products(
        db_session, ProductQuery(category="running shoes", max_price=BUDGET_5K, limit=10)
    )
    scores = [match.match_score for match in result.results]
    assert scores == sorted(scores, reverse=True)


def test_size_filter_only_returns_products_stocking_that_size(db_session):
    result = discovery.search_products(
        db_session, ProductQuery(category="running shoes", size="8", limit=20)
    )
    assert result.results
    assert all(8 in match.attributes.get("sizes", []) for match in result.results)


def test_categories_are_listed(db_session):
    categories = discovery.list_categories(db_session)
    assert "running shoes" in categories
