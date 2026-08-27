from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.models.enums import RiskDecision, RiskLevel


class RiskRequest(BaseModel):
    customer_id: uuid.UUID
    amount: int = Field(ge=1, description="Transaction amount in paise")
    merchant_id: uuid.UUID | None = None
    transaction_id: uuid.UUID | None = Field(
        default=None, description="When set, the assessment is persisted against it"
    )


class RiskFeature(BaseModel):
    """One scored signal. `value` is normalised to 0-1 before weighting."""

    name: str
    value: float = Field(ge=0, le=1)
    weight: float = Field(ge=0, le=1)
    contribution: float = Field(ge=0, le=1)
    detail: str


class RiskResult(BaseModel):
    customer_id: uuid.UUID
    amount: int
    amount_display: str
    risk_score: float = Field(ge=0, le=1)
    risk_level: RiskLevel
    decision: RiskDecision
    reasons: list[str]
    features: list[RiskFeature]
    thresholds: dict[str, float]
