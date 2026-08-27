import pytest

from app.agents.base import AgentPermissionError
from app.agents.negotiation import negotiation_agent
from app.core.money import rupees_to_paise
from app.schemas.negotiation import NegotiationRequest, NegotiationStatus
from app.schemas.quote import QuoteDecision
from app.services import merchant as merchant_service
from app.services import negotiation as negotiation_service
from app.services import policy_config
from tests.test_merchant_agent import make_product


def run(product, monkeypatch, *, max_rounds: int = 3, **kwargs):
    monkeypatch.setattr(merchant_service, "load_product", lambda _session, _id: product)
    monkeypatch.setattr(
        policy_config, "get_count", lambda _session, _key, _default: max_rounds
    )
    return negotiation_service.negotiate(
        None, NegotiationRequest(product_id=product.id, **kwargs)
    )


def test_negotiation_settles_above_the_merchant_floor(monkeypatch):
    product = make_product()  # ₹4,800 list, ₹4,500 floor, 10% cap, 3% auto-accept
    result = run(product, monkeypatch)

    assert result.status is NegotiationStatus.AGREED
    assert result.agreed_unit_price is not None
    assert result.agreed_unit_price >= rupees_to_paise(4_500)
    assert result.agreed_unit_price <= product.list_price
    assert result.savings == product.list_price - result.agreed_unit_price


def test_round_limit_comes_from_policy_and_is_never_exceeded(monkeypatch):
    product = make_product()

    for limit in (1, 2, 3):
        result = run(product, monkeypatch, max_rounds=limit)
        assert result.max_rounds == limit
        assert result.rounds_used <= limit


def test_a_permissive_policy_value_cannot_make_the_loop_unbounded(monkeypatch):
    result = run(make_product(), monkeypatch, max_rounds=999)

    assert result.max_rounds == negotiation_service.ABSOLUTE_MAX_ROUNDS
    assert result.rounds_used <= negotiation_service.ABSOLUTE_MAX_ROUNDS


def test_budget_below_the_floor_ends_without_an_agreement(monkeypatch):
    result = run(make_product(), monkeypatch, budget_max=rupees_to_paise(3_000))

    assert result.status is NegotiationStatus.BUDGET_EXCEEDED
    assert result.agreed_unit_price is None
    assert result.agreed_total is None


def test_agreed_price_never_exceeds_the_buyer_budget(monkeypatch):
    product = make_product()

    for budget_rupees in (4_500, 4_600, 4_700, 4_800):
        result = run(product, monkeypatch, budget_max=rupees_to_paise(budget_rupees))
        if result.agreed_unit_price is not None:
            assert result.agreed_unit_price <= rupees_to_paise(budget_rupees)


def test_buyer_never_offers_above_its_ceiling(monkeypatch):
    budget = rupees_to_paise(4_650)
    result = run(make_product(), monkeypatch, budget_max=budget)

    assert all(entry.buyer_offer <= budget for entry in result.rounds)


def test_offers_and_counters_converge(monkeypatch):
    result = run(make_product(), monkeypatch, budget_max=rupees_to_paise(4_800))

    offers = [entry.buyer_offer for entry in result.rounds]
    counters = [
        entry.merchant_price
        for entry in result.rounds
        if entry.merchant_decision is QuoteDecision.COUNTER
    ]

    assert offers == sorted(offers)
    assert counters == sorted(counters, reverse=True)
    # The buyer never pays more than a price already on the table.
    assert result.agreed_unit_price is not None
    assert result.agreed_unit_price <= min(counters)


def test_negotiation_is_deterministic(monkeypatch):
    product = make_product()
    first = run(product, monkeypatch)
    second = run(product, monkeypatch)

    assert first.model_dump(exclude={"product_id"}) == second.model_dump(exclude={"product_id"})


def test_unavailable_product_stops_immediately(monkeypatch):
    result = run(make_product(online=False), monkeypatch)

    assert result.status is NegotiationStatus.UNAVAILABLE
    assert result.rounds_used == 1


def test_transcript_never_reveals_the_floor(monkeypatch):
    result = run(make_product(), monkeypatch)
    serialised = result.model_dump()

    assert "floor_price" not in serialised
    assert all("floor" not in entry.merchant_rationale.lower() for entry in result.rounds)


def test_negotiation_agent_cannot_pay_for_what_it_agrees():
    with pytest.raises(AgentPermissionError):
        negotiation_agent.check_tool("payment_execute")
