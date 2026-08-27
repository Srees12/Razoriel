import uuid

import pytest

from app.agents.base import AgentPermissionError
from app.agents.policy import policy_engine
from app.core.money import rupees_to_paise
from app.models.enums import PolicyDecision, RiskDecision, RiskLevel
from app.schemas.policy import PolicyRequest
from app.schemas.risk import RiskResult
from app.services import policy as policy_service
from app.services import policy_config
from app.services import risk as risk_service
from tests.test_risk import make_merchant


def a_risk_result(
    *, score: float = 0.1, level: RiskLevel = RiskLevel.LOW, decision: RiskDecision | None = None
) -> RiskResult:
    return RiskResult(
        customer_id=uuid.uuid4(),
        amount=1,
        amount_display="₹0.01",
        risk_score=score,
        risk_level=level,
        decision=decision
        or {
            RiskLevel.LOW: RiskDecision.APPROVE,
            RiskLevel.MEDIUM: RiskDecision.REVIEW,
            RiskLevel.HIGH: RiskDecision.BLOCK,
        }[level],
        reasons=[],
        features=[],
        thresholds={"medium": 0.4, "high": 0.7},
    )


def evaluate(
    monkeypatch,
    *,
    amount: int = rupees_to_paise(2_000),
    risk: RiskResult | None = None,
    merchant=None,
    currency: str = "INR",
    autonomous: int = rupees_to_paise(5_000),
    high_value: int = rupees_to_paise(25_000),
):
    limits = {
        policy_service.AUTONOMOUS_LIMIT_POLICY_KEY: autonomous,
        policy_service.HIGH_VALUE_LIMIT_POLICY_KEY: high_value,
    }

    class FakeSession:
        def get(self, _model, identifier):
            return merchant if merchant is not None and identifier == merchant.id else None

        def flush(self):
            pass

    monkeypatch.setattr(risk_service, "assess", lambda _s, _r: risk or a_risk_result())
    monkeypatch.setattr(
        policy_config, "get_amount", lambda _s, key, default: limits.get(key, default)
    )
    return policy_service.evaluate(
        FakeSession(),
        PolicyRequest(
            customer_id=uuid.uuid4(),
            amount=amount,
            merchant_id=merchant.id if merchant else None,
            currency=currency,
        ),
    )


def test_small_low_risk_purchase_is_autonomous(monkeypatch):
    result = evaluate(monkeypatch)

    assert result.decision is PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED
    assert result.approval_required is False
    assert all(rule.passed for rule in result.rules)


def test_above_the_autonomous_limit_needs_a_human(monkeypatch):
    result = evaluate(monkeypatch, amount=rupees_to_paise(9_000))

    assert result.decision is PolicyDecision.HUMAN_APPROVAL_REQUIRED
    assert result.approval_required is True
    assert "autonomous_limit" in {rule.code for rule in result.rules if not rule.passed}


def test_above_the_high_value_ceiling_is_blocked(monkeypatch):
    result = evaluate(monkeypatch, amount=rupees_to_paise(40_000))

    assert result.decision is PolicyDecision.TRANSACTION_BLOCKED
    assert result.approval_required is False


def test_high_risk_is_blocked_regardless_of_a_tiny_amount(monkeypatch):
    result = evaluate(monkeypatch, amount=100, risk=a_risk_result(score=0.9, level=RiskLevel.HIGH))

    assert result.decision is PolicyDecision.TRANSACTION_BLOCKED
    assert "risk_block" in {rule.code for rule in result.rules if not rule.passed}


def test_medium_risk_escalates_a_small_purchase(monkeypatch):
    result = evaluate(
        monkeypatch, amount=100, risk=a_risk_result(score=0.5, level=RiskLevel.MEDIUM)
    )

    assert result.decision is PolicyDecision.HUMAN_APPROVAL_REQUIRED


def test_the_most_restrictive_rule_wins(monkeypatch):
    result = evaluate(
        monkeypatch,
        amount=rupees_to_paise(40_000),
        risk=a_risk_result(score=0.5, level=RiskLevel.MEDIUM),
    )
    failed = {rule.code for rule in result.rules if not rule.passed}

    assert {"high_value_ceiling", "risk_review", "autonomous_limit"} <= failed
    assert result.decision is PolicyDecision.TRANSACTION_BLOCKED


def test_a_permissive_policy_row_cannot_raise_the_autonomous_ceiling(monkeypatch):
    result = evaluate(
        monkeypatch,
        amount=rupees_to_paise(20_000),
        autonomous=rupees_to_paise(1_00_000),
        high_value=rupees_to_paise(1_00_000),
    )

    assert result.autonomous_limit == policy_service.ABSOLUTE_AUTONOMOUS_CEILING
    assert result.decision is PolicyDecision.HUMAN_APPROVAL_REQUIRED


def test_a_tighter_policy_row_is_honoured(monkeypatch):
    result = evaluate(monkeypatch, amount=rupees_to_paise(2_000), autonomous=rupees_to_paise(1_000))

    assert result.autonomous_limit == rupees_to_paise(1_000)
    assert result.decision is PolicyDecision.HUMAN_APPROVAL_REQUIRED


def test_an_unverified_merchant_needs_a_human(monkeypatch):
    result = evaluate(monkeypatch, merchant=make_merchant(verified=False))

    assert result.decision is PolicyDecision.HUMAN_APPROVAL_REQUIRED


def test_an_offline_merchant_is_blocked(monkeypatch):
    merchant = make_merchant()
    merchant.is_online = False

    result = evaluate(monkeypatch, merchant=merchant)

    assert result.decision is PolicyDecision.TRANSACTION_BLOCKED


def test_a_non_inr_amount_is_blocked(monkeypatch):
    result = evaluate(monkeypatch, currency="USD")

    assert result.decision is PolicyDecision.TRANSACTION_BLOCKED


def test_every_rule_is_reported_whether_or_not_it_fired(monkeypatch):
    allowed = evaluate(monkeypatch)
    blocked = evaluate(monkeypatch, amount=rupees_to_paise(40_000))

    assert len(allowed.rules) == len(blocked.rules) == 7
    assert len({rule.code for rule in allowed.rules}) == 7


def test_the_reason_names_the_binding_rules_only(monkeypatch):
    result = evaluate(monkeypatch, amount=rupees_to_paise(9_000))

    assert "autonomous limit" in result.reason
    assert "ceiling" not in result.reason


def test_evaluation_is_deterministic(monkeypatch):
    first = evaluate(monkeypatch, amount=rupees_to_paise(9_000))
    second = evaluate(monkeypatch, amount=rupees_to_paise(9_000))

    assert first.decision is second.decision
    assert first.rules == second.rules


def test_the_policy_engine_cannot_execute_a_payment():
    with pytest.raises(AgentPermissionError):
        policy_engine.check_tool("payment_execute")
