import uuid
from datetime import date

import pytest

from app.agents.base import AgentPermissionError
from app.agents.risk import risk_agent
from app.core.money import rupees_to_paise
from app.models.catalog import Customer, Merchant
from app.models.enums import RiskDecision, RiskLevel
from app.schemas.risk import RiskRequest
from app.services import policy_config
from app.services import risk as risk_service


def make_customer(
    *, average: int = rupees_to_paise(4_000), age_days: int = 400, failures: int = 0
) -> Customer:
    return Customer(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        city="Chennai",
        account_age_days=age_days,
        average_transaction_amount=average,
        total_transactions=20,
        failed_payment_count=failures,
    )


def make_merchant(*, verified: bool = True, rating: float = 4.6) -> Merchant:
    return Merchant(
        id=uuid.uuid4(),
        name="Stride Athletics",
        slug="stride",
        is_verified=verified,
        is_online=True,
        rating=rating,
        merchant_since=date(2022, 1, 1),
        max_discount_percent=10,
        auto_accept_discount_percent=3,
        default_delivery_days=3,
    )


def score(
    monkeypatch,
    *,
    customer: Customer | None = None,
    merchant: Merchant | None = None,
    amount: int = rupees_to_paise(4_500),
    recent_transactions: int = 0,
    thresholds: tuple[float, float] = (0.4, 0.7),
):
    customer = customer or make_customer()
    merchant = merchant if merchant is not None else make_merchant()
    lookup = {customer.id: customer, merchant.id: merchant}

    class FakeSession:
        def get(self, _model, identifier):
            return lookup.get(identifier)

        def add(self, _entity):
            raise AssertionError("Persistence requires an explicit transaction_id.")

    monkeypatch.setattr(
        risk_service, "_velocity", lambda _session, _id: (min(recent_transactions / 5, 1.0), "")
    )
    monkeypatch.setattr(
        policy_config,
        "get_float",
        lambda _s, _k, field, _d: thresholds[0] if field == "medium" else thresholds[1],
    )
    monkeypatch.setattr(
        policy_config, "get_amount", lambda _s, _k, _d: rupees_to_paise(25_000)
    )
    return risk_service.assess(
        FakeSession(),
        RiskRequest(customer_id=customer.id, amount=amount, merchant_id=merchant.id),
    )


def test_weights_sum_to_one():
    assert round(sum(risk_service.WEIGHTS.values()), 6) == 1.0


def test_routine_purchase_by_an_established_customer_is_low_risk(monkeypatch):
    result = score(monkeypatch)

    assert result.risk_level is RiskLevel.LOW
    assert result.decision is RiskDecision.APPROVE
    assert 0 <= result.risk_score < 0.4


def test_large_unusual_purchase_from_a_new_account_escalates(monkeypatch):
    result = score(
        monkeypatch,
        customer=make_customer(average=rupees_to_paise(800), age_days=3, failures=3),
        merchant=make_merchant(verified=False, rating=3.2),
        amount=rupees_to_paise(60_000),
        recent_transactions=5,
    )

    assert result.risk_level is RiskLevel.HIGH
    assert result.decision is RiskDecision.BLOCK
    assert result.reasons


def test_score_stays_within_bounds_across_extremes(monkeypatch):
    for amount in (1, rupees_to_paise(1_00_000)):
        for age in (0, 5_000):
            result = score(
                monkeypatch, customer=make_customer(age_days=age), amount=amount
            )
            assert 0 <= result.risk_score <= 1
            assert all(0 <= feature.value <= 1 for feature in result.features)


def test_thresholds_come_from_policy(monkeypatch):
    lenient = score(monkeypatch, amount=rupees_to_paise(20_000), thresholds=(0.9, 0.95))
    strict = score(monkeypatch, amount=rupees_to_paise(20_000), thresholds=(0.05, 0.1))

    assert lenient.risk_score == strict.risk_score
    assert lenient.risk_level is RiskLevel.LOW
    assert strict.risk_level is RiskLevel.HIGH
    assert strict.thresholds == {"medium": 0.05, "high": 0.1}


def test_an_unverified_merchant_is_the_worst_case_for_that_feature(monkeypatch):
    trusted = score(monkeypatch)
    untrusted = score(monkeypatch, merchant=make_merchant(verified=False))

    assert untrusted.risk_score > trusted.risk_score
    assert any("not a verified merchant" in reason for reason in untrusted.reasons)


def test_missing_history_is_treated_as_uncertain_not_safe(monkeypatch):
    result = score(monkeypatch, customer=make_customer(average=0))
    feature = next(f for f in result.features if f.name == "amount_vs_history")

    assert feature.value == 0.5


def test_scoring_is_deterministic(monkeypatch):
    first = score(monkeypatch, amount=rupees_to_paise(9_000))
    second = score(monkeypatch, amount=rupees_to_paise(9_000))

    assert first.risk_score == second.risk_score
    assert first.features == second.features


def test_score_is_the_sum_of_its_contributions(monkeypatch):
    result = score(monkeypatch, amount=rupees_to_paise(9_000))

    assert result.risk_score == pytest.approx(
        min(sum(feature.contribution for feature in result.features), 1.0), abs=0.001
    )


def test_risk_agent_cannot_move_money():
    with pytest.raises(AgentPermissionError):
        risk_agent.check_tool("payment_execute")
