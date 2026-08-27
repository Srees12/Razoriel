import uuid
from datetime import date

import pytest

from app.agents.base import AgentPermissionError
from app.agents.merchant import merchant_agent
from app.core.money import rupees_to_paise
from app.models.catalog import Merchant, Product
from app.schemas.quote import QuoteDecision, QuoteRequest
from app.services import merchant as merchant_service


def make_product(
    *,
    list_price: int = rupees_to_paise(4_800),
    min_price: int = rupees_to_paise(4_500),
    max_discount: int = 10,
    auto_accept: int = 3,
    stock: int = 5,
    negotiable: bool = True,
    online: bool = True,
) -> Product:
    seller = Merchant(
        id=uuid.uuid4(),
        name="Striderly",
        slug="striderly",
        is_verified=True,
        is_online=online,
        rating=4.5,
        merchant_since=date(2023, 1, 1),
        max_discount_percent=max_discount,
        auto_accept_discount_percent=auto_accept,
        default_delivery_days=3,
    )
    return Product(
        id=uuid.uuid4(),
        merchant_id=seller.id,
        merchant=seller,
        name="Velocity Runner X",
        category="running shoes",
        description="",
        attributes={"sizes": [8]},
        list_price=list_price,
        min_acceptable_price=min_price,
        stock_quantity=stock,
        delivery_days=3,
        is_negotiable=negotiable,
        rating=4.6,
    )


def build(product: Product, monkeypatch, **kwargs):
    monkeypatch.setattr(merchant_service, "load_product", lambda _session, _id: product)
    return merchant_service.build_quote(None, QuoteRequest(product_id=product.id, **kwargs))


def test_floor_is_the_tighter_of_min_price_and_max_discount():
    # 10% off ₹4,800 is ₹4,320, but the product floor of ₹4,500 is higher and wins.
    constraints = merchant_service.constraints_for(make_product())
    assert constraints.floor_price == rupees_to_paise(4_500)

    # Now the discount cap is the binding limit: 2% off ₹4,800 is ₹4,704.
    constraints = merchant_service.constraints_for(
        make_product(min_price=rupees_to_paise(4_000), max_discount=2)
    )
    assert constraints.floor_price == rupees_to_paise(4_704)


@pytest.mark.parametrize("offer_rupees", [1, 100, 3_000, 4_000, 4_499])
def test_no_offer_ever_buys_below_the_floor(monkeypatch, offer_rupees):
    product = make_product()
    for round_number in (1, 2, 3, 4, 5):
        result = build(
            product,
            monkeypatch,
            offered_unit_price=rupees_to_paise(offer_rupees),
            round_number=round_number,
        )
        assert result.decision is QuoteDecision.COUNTER
        assert result.unit_price >= rupees_to_paise(4_500)


def test_auto_accept_band(monkeypatch):
    product = make_product()
    # 3% off ₹4,800 is ₹4,656; anything at or above it is taken immediately.
    result = build(product, monkeypatch, offered_unit_price=rupees_to_paise(4_656))

    assert result.decision is QuoteDecision.ACCEPT
    assert result.unit_price == rupees_to_paise(4_656)
    assert result.is_final


def test_accepting_never_charges_more_than_the_buyer_offered(monkeypatch):
    product = make_product()
    result = build(product, monkeypatch, offered_unit_price=rupees_to_paise(4_700))

    assert result.unit_price == rupees_to_paise(4_700)


def test_offer_above_list_is_not_upsold(monkeypatch):
    product = make_product()
    result = build(product, monkeypatch, offered_unit_price=rupees_to_paise(9_000))

    assert result.unit_price == rupees_to_paise(4_800)


def test_counters_soften_across_rounds_but_stop_at_the_floor(monkeypatch):
    product = make_product()
    prices = [
        build(
            product, monkeypatch, offered_unit_price=rupees_to_paise(4_000), round_number=round_no
        ).unit_price
        for round_no in (1, 2, 3, 4)
    ]

    assert prices == sorted(prices, reverse=True)
    assert prices[-1] == rupees_to_paise(4_500)
    assert prices[0] > prices[-1]


def test_final_flag_is_set_only_at_the_floor(monkeypatch):
    product = make_product()
    first = build(product, monkeypatch, offered_unit_price=rupees_to_paise(4_000), round_number=1)
    last = build(product, monkeypatch, offered_unit_price=rupees_to_paise(4_000), round_number=3)

    assert first.is_final is False
    assert last.is_final is True


def test_non_negotiable_product_rejects_a_discount(monkeypatch):
    product = make_product(negotiable=False)
    result = build(product, monkeypatch, offered_unit_price=rupees_to_paise(4_600))

    assert result.decision is QuoteDecision.REJECT
    assert result.unit_price == rupees_to_paise(4_800)


def test_insufficient_stock_and_offline_merchant_are_rejected(monkeypatch):
    thin = build(make_product(stock=1), monkeypatch, quantity=3)
    offline = build(make_product(online=False), monkeypatch)

    assert thin.decision is QuoteDecision.REJECT
    assert "stock" in thin.rationale.lower()
    assert offline.decision is QuoteDecision.REJECT


def test_totals_multiply_by_quantity(monkeypatch):
    result = build(make_product(), monkeypatch, quantity=3)

    assert result.total_price == result.unit_price * 3
    assert result.total_price_display == "₹14,400.00"


def test_quote_never_leaks_the_floor(monkeypatch):
    result = build(make_product(), monkeypatch, offered_unit_price=rupees_to_paise(4_000))
    serialised = result.model_dump()

    assert "min_acceptable_price" not in serialised
    assert "floor_price" not in serialised
    assert "max_discount_percent" not in serialised
    assert rupees_to_paise(4_500) not in [
        value for key, value in serialised.items() if key != "unit_price"
    ]


def test_merchant_agent_cannot_execute_payments():
    with pytest.raises(AgentPermissionError):
        merchant_agent.check_tool("payment_execute")
