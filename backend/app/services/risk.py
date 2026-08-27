"""Deterministic risk scoring.

Every signal is a number computed from the database: how far the amount is outside the
customer's normal spend, how new the account is, how often their payments have failed,
how trusted the merchant is, and how fast transactions are arriving. Each is normalised
to 0-1, multiplied by a fixed weight, and summed. The same inputs always score the same,
the score is explainable line by line, and no model is consulted or can override it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.money import format_inr, rupees_to_paise
from app.models.catalog import Customer, Merchant
from app.models.enums import RiskDecision, RiskLevel
from app.models.transaction import RiskAssessment, Transaction
from app.schemas.risk import RiskFeature, RiskRequest, RiskResult
from app.services import policy_config

WEIGHTS = {
    "amount_vs_history": 0.30,
    "amount_absolute": 0.15,
    "account_age": 0.15,
    "failure_history": 0.15,
    "merchant_trust": 0.15,
    "velocity": 0.10,
}

THRESHOLD_POLICY_KEY = "risk_thresholds"
DEFAULT_MEDIUM_THRESHOLD = 0.4
DEFAULT_HIGH_THRESHOLD = 0.7

HIGH_VALUE_POLICY_KEY = "high_value_limit"
DEFAULT_HIGH_VALUE_LIMIT = rupees_to_paise(25_000)

# A brand-new account scores 1 on age; by this many days the signal has decayed to 0.
ESTABLISHED_ACCOUNT_DAYS = 180
# Spending this multiple of the customer's average is treated as fully anomalous.
ANOMALY_MULTIPLE = 5.0
VELOCITY_WINDOW_HOURS = 24
VELOCITY_SATURATION = 5
FAILURE_SATURATION = 5


class CustomerUnknown(LookupError):
    pass


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _amount_vs_history(customer: Customer, amount: int) -> tuple[float, str]:
    average = customer.average_transaction_amount
    if average <= 0:
        # No spending history to compare against; treat as moderately unusual rather
        # than safe, because "we know nothing" is not the same as "we know it is fine".
        return 0.5, "No spending history for this customer."
    multiple = amount / average
    score = _clamp((multiple - 1) / (ANOMALY_MULTIPLE - 1))
    return score, f"{multiple:.1f}x the customer's average of {format_inr(average)}."


def _amount_absolute(amount: int, high_value_limit: int) -> tuple[float, str]:
    score = _clamp(amount / high_value_limit) if high_value_limit else 1.0
    return score, (
        f"{format_inr(amount)} against a high-value limit of {format_inr(high_value_limit)}."
    )


def _account_age(customer: Customer) -> tuple[float, str]:
    days = max(customer.account_age_days, 0)
    score = _clamp(1 - days / ESTABLISHED_ACCOUNT_DAYS)
    return score, f"Account is {days} day(s) old."


def _failure_history(customer: Customer) -> tuple[float, str]:
    failures = max(customer.failed_payment_count, 0)
    score = _clamp(failures / FAILURE_SATURATION)
    return score, f"{failures} previous failed payment(s)."


def _merchant_trust(merchant: Merchant | None) -> tuple[float, str]:
    if merchant is None:
        return 0.5, "No merchant selected yet."
    if not merchant.is_verified:
        return 1.0, f"{merchant.name} is not a verified merchant."
    rating_gap = _clamp((5 - float(merchant.rating)) / 2)
    return rating_gap * 0.5, f"{merchant.name} is verified, rated {float(merchant.rating):.1f}."


def _velocity(session: Session, customer_id: uuid.UUID) -> tuple[float, str]:
    since = datetime.now(UTC) - timedelta(hours=VELOCITY_WINDOW_HOURS)
    recent = session.execute(
        select(func.count())
        .select_from(Transaction)
        .where(Transaction.customer_id == customer_id)
        .where(Transaction.created_at >= since)
    ).scalar_one()
    score = _clamp(recent / VELOCITY_SATURATION)
    return score, f"{recent} transaction(s) in the last {VELOCITY_WINDOW_HOURS}h."


def _level_and_decision(
    score: float, medium: float, high: float
) -> tuple[RiskLevel, RiskDecision]:
    if score >= high:
        return RiskLevel.HIGH, RiskDecision.BLOCK
    if score >= medium:
        return RiskLevel.MEDIUM, RiskDecision.REVIEW
    return RiskLevel.LOW, RiskDecision.APPROVE


def assess(session: Session, request: RiskRequest) -> RiskResult:
    customer = session.get(Customer, request.customer_id)
    if customer is None:
        raise CustomerUnknown("Customer not found.")
    merchant = session.get(Merchant, request.merchant_id) if request.merchant_id else None

    medium = policy_config.get_float(
        session, THRESHOLD_POLICY_KEY, "medium", DEFAULT_MEDIUM_THRESHOLD
    )
    high = policy_config.get_float(session, THRESHOLD_POLICY_KEY, "high", DEFAULT_HIGH_THRESHOLD)
    high_value_limit = policy_config.get_amount(
        session, HIGH_VALUE_POLICY_KEY, DEFAULT_HIGH_VALUE_LIMIT
    )

    raw = {
        "amount_vs_history": _amount_vs_history(customer, request.amount),
        "amount_absolute": _amount_absolute(request.amount, high_value_limit),
        "account_age": _account_age(customer),
        "failure_history": _failure_history(customer),
        "merchant_trust": _merchant_trust(merchant),
        "velocity": _velocity(session, customer.id),
    }

    features = [
        RiskFeature(
            name=name,
            value=round(value, 3),
            weight=WEIGHTS[name],
            contribution=round(value * WEIGHTS[name], 3),
            detail=detail,
        )
        for name, (value, detail) in raw.items()
    ]
    score = round(min(sum(feature.contribution for feature in features), 1.0), 3)
    level, decision = _level_and_decision(score, medium, high)

    # Reasons are the signals that actually moved the score, biggest first.
    reasons = [
        feature.detail
        for feature in sorted(features, key=lambda item: item.contribution, reverse=True)
        if feature.contribution >= 0.05
    ][:4]

    if request.transaction_id is not None:
        session.add(
            RiskAssessment(
                transaction_id=request.transaction_id,
                risk_score=score,
                risk_level=level,
                decision=decision,
                reasons=reasons,
                features={feature.name: feature.value for feature in features},
            )
        )
        session.flush()

    return RiskResult(
        customer_id=customer.id,
        amount=request.amount,
        amount_display=format_inr(request.amount),
        risk_score=score,
        risk_level=level,
        decision=decision,
        reasons=reasons,
        features=features,
        thresholds={"medium": medium, "high": high},
    )
