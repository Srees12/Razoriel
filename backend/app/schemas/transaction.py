from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.enums import (
    AgentName,
    EventStatus,
    PolicyDecision,
    RiskLevel,
    TransactionStatus,
)
from app.schemas.intent import MAX_REQUEST_CHARS, PurchaseIntent
from app.schemas.negotiation import NegotiationResult
from app.schemas.policy import PolicyEvaluation


class TransactionStart(BaseModel):
    customer_id: uuid.UUID
    text: str = Field(min_length=1, max_length=MAX_REQUEST_CHARS)
    budget_max: int | None = Field(
        default=None, ge=1, description="Per-unit ceiling in paise; overrides the parsed budget"
    )


class ApprovalDecision(BaseModel):
    approved: bool
    approver: str = Field(default="operator", max_length=80)
    note: str = Field(default="", max_length=400)


class TransactionEvent(BaseModel):
    agent: AgentName
    event: str
    summary: str
    status: EventStatus
    created_at: datetime


class TransactionView(BaseModel):
    id: uuid.UUID
    customer_id: uuid.UUID
    merchant_id: uuid.UUID | None
    product_id: uuid.UUID | None
    status: TransactionStatus
    request_text: str
    original_amount: int | None
    negotiated_amount: int | None
    amount_display: str | None
    budget_max: int | None
    risk_score: float | None
    risk_level: RiskLevel | None
    policy_decision: PolicyDecision | None
    approval_required: bool
    created_at: datetime
    events: list[TransactionEvent]


class TransactionRun(BaseModel):
    """The result of advancing a transaction as far as it can currently go."""

    transaction: TransactionView
    intent: PurchaseIntent | None = None
    negotiation: NegotiationResult | None = None
    policy: PolicyEvaluation | None = None
    stopped_because: str
