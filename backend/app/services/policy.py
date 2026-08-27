"""The policy engine: the only place that says whether money may move.

Every rule is a plain comparison against a value in the `policies` table, and the verdict is
the most restrictive rule that fired. The caller cannot pass in a risk score — the engine runs
the risk assessment itself — so nothing upstream, model or human, can lower the bar by
describing the transaction favourably.

The verdict is a permission, not an action. Nothing here charges anything.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.money import format_inr, rupees_to_paise
from app.models.catalog import Merchant
from app.models.enums import PolicyDecision, RiskDecision
from app.models.transaction import Transaction
from app.schemas.policy import PolicyEvaluation, PolicyRequest, PolicyRuleResult
from app.schemas.risk import RiskRequest, RiskResult
from app.services import policy_config
from app.services import risk as risk_service

AUTONOMOUS_LIMIT_POLICY_KEY = "autonomous_limit"
HIGH_VALUE_LIMIT_POLICY_KEY = "high_value_limit"
DEFAULT_AUTONOMOUS_LIMIT = rupees_to_paise(5_000)
DEFAULT_HIGH_VALUE_LIMIT = rupees_to_paise(25_000)

# A ceiling no policy row can raise: whatever the table says, an agent-initiated payment
# above this never proceeds without a human. Configuration can tighten, never loosen.
ABSOLUTE_AUTONOMOUS_CEILING = rupees_to_paise(10_000)

SUPPORTED_CURRENCY = "INR"

_SEVERITY = {
    PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED: 0,
    PolicyDecision.HUMAN_APPROVAL_REQUIRED: 1,
    PolicyDecision.TRANSACTION_BLOCKED: 2,
}


class TransactionUnknown(LookupError):
    pass


def _rule(code: str, imposed: PolicyDecision, triggered: bool, detail: str) -> PolicyRuleResult:
    return PolicyRuleResult(
        code=code,
        decision=imposed if triggered else PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED,
        passed=not triggered,
        detail=detail,
    )


def _limits(session: Session) -> tuple[int, int]:
    autonomous = policy_config.get_amount(
        session, AUTONOMOUS_LIMIT_POLICY_KEY, DEFAULT_AUTONOMOUS_LIMIT
    )
    high_value = policy_config.get_amount(
        session, HIGH_VALUE_LIMIT_POLICY_KEY, DEFAULT_HIGH_VALUE_LIMIT
    )
    autonomous = max(0, min(autonomous, ABSOLUTE_AUTONOMOUS_CEILING))
    # An autonomous limit above the high-value limit would be incoherent; the tighter wins.
    return min(autonomous, high_value), high_value


def _rules(
    request: PolicyRequest,
    risk: RiskResult,
    merchant: Merchant | None,
    autonomous_limit: int,
    high_value_limit: int,
) -> list[PolicyRuleResult]:
    return [
        _rule(
            "currency_supported",
            PolicyDecision.TRANSACTION_BLOCKED,
            request.currency.upper() != SUPPORTED_CURRENCY,
            f"Currency is {request.currency.upper()}; only {SUPPORTED_CURRENCY} is supported.",
        ),
        _rule(
            "high_value_ceiling",
            PolicyDecision.TRANSACTION_BLOCKED,
            request.amount > high_value_limit,
            f"{format_inr(request.amount)} against a hard ceiling of "
            f"{format_inr(high_value_limit)}.",
        ),
        _rule(
            "risk_block",
            PolicyDecision.TRANSACTION_BLOCKED,
            risk.decision is RiskDecision.BLOCK,
            f"Risk score {risk.risk_score} is {risk.risk_level}.",
        ),
        _rule(
            "risk_review",
            PolicyDecision.HUMAN_APPROVAL_REQUIRED,
            risk.decision is RiskDecision.REVIEW,
            f"Risk score {risk.risk_score} is {risk.risk_level}.",
        ),
        _rule(
            "autonomous_limit",
            PolicyDecision.HUMAN_APPROVAL_REQUIRED,
            request.amount > autonomous_limit,
            f"{format_inr(request.amount)} against an autonomous limit of "
            f"{format_inr(autonomous_limit)}.",
        ),
        _rule(
            "merchant_verified",
            PolicyDecision.HUMAN_APPROVAL_REQUIRED,
            merchant is not None and not merchant.is_verified,
            "Merchant is unverified." if merchant else "No merchant on the request.",
        ),
        _rule(
            "merchant_online",
            PolicyDecision.TRANSACTION_BLOCKED,
            merchant is not None and not merchant.is_online,
            "Merchant is offline." if merchant else "No merchant on the request.",
        ),
    ]


def _record(session: Session, request: PolicyRequest, evaluation: PolicyEvaluation) -> None:
    transaction = session.get(Transaction, request.transaction_id)
    if transaction is None:
        raise TransactionUnknown("Transaction not found.")
    transaction.risk_score = evaluation.risk.risk_score
    transaction.risk_level = evaluation.risk.risk_level
    transaction.policy_decision = evaluation.decision
    transaction.approval_required = evaluation.approval_required
    session.flush()


def evaluate(session: Session, request: PolicyRequest) -> PolicyEvaluation:
    merchant = session.get(Merchant, request.merchant_id) if request.merchant_id else None
    risk = risk_service.assess(
        session,
        RiskRequest(
            customer_id=request.customer_id,
            amount=request.amount,
            merchant_id=request.merchant_id,
            transaction_id=request.transaction_id,
        ),
    )
    autonomous_limit, high_value_limit = _limits(session)
    rules = _rules(request, risk, merchant, autonomous_limit, high_value_limit)

    failed = [rule for rule in rules if not rule.passed]
    decision = max(
        (rule.decision for rule in failed),
        key=lambda item: _SEVERITY[item],
        default=PolicyDecision.AUTONOMOUS_PAYMENT_ALLOWED,
    )
    binding = [rule for rule in failed if rule.decision is decision]
    reason = (
        "; ".join(rule.detail for rule in binding)
        if binding
        else f"Within the autonomous limit of {format_inr(autonomous_limit)} at low risk."
    )

    evaluation = PolicyEvaluation(
        customer_id=request.customer_id,
        amount=request.amount,
        amount_display=format_inr(request.amount),
        decision=decision,
        approval_required=decision is PolicyDecision.HUMAN_APPROVAL_REQUIRED,
        reason=reason,
        autonomous_limit=autonomous_limit,
        autonomous_limit_display=format_inr(autonomous_limit),
        high_value_limit=high_value_limit,
        high_value_limit_display=format_inr(high_value_limit),
        rules=rules,
        risk=risk,
    )

    if request.transaction_id is not None:
        _record(session, request, evaluation)
    return evaluation
