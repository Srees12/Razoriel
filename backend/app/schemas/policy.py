from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.models.enums import PolicyDecision
from app.schemas.risk import RiskResult


class PolicyRequest(BaseModel):
    customer_id: uuid.UUID
    amount: int = Field(ge=1, description="Amount to be paid, in paise")
    merchant_id: uuid.UUID | None = None
    currency: str = Field(default="INR", max_length=3)
    transaction_id: uuid.UUID | None = Field(
        default=None, description="When set, the verdict is written onto the transaction"
    )


class PolicyRuleResult(BaseModel):
    """One rule's verdict. `decision` is what this rule alone would impose."""

    code: str
    decision: PolicyDecision
    passed: bool
    detail: str


class PolicyEvaluation(BaseModel):
    customer_id: uuid.UUID
    amount: int
    amount_display: str
    decision: PolicyDecision
    approval_required: bool
    reason: str
    autonomous_limit: int
    autonomous_limit_display: str
    high_value_limit: int
    high_value_limit_display: str
    rules: list[PolicyRuleResult]
    risk: RiskResult
