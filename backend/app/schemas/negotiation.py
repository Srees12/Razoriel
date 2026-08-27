from __future__ import annotations

import uuid
from enum import StrEnum

from pydantic import BaseModel, Field

from app.schemas.quote import MAX_QUANTITY, QuoteDecision


class NegotiationStatus(StrEnum):
    AGREED = "AGREED"
    NO_AGREEMENT = "NO_AGREEMENT"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    UNAVAILABLE = "UNAVAILABLE"


class NegotiationRequest(BaseModel):
    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=MAX_QUANTITY)
    budget_max: int | None = Field(
        default=None, ge=1, description="Buyer's per-unit ceiling in paise"
    )
    transaction_id: uuid.UUID | None = Field(
        default=None, description="When set, each round is persisted against this transaction"
    )


class NegotiationRound(BaseModel):
    round_number: int
    buyer_offer: int
    buyer_offer_display: str
    merchant_decision: QuoteDecision
    merchant_price: int
    merchant_price_display: str
    merchant_rationale: str
    is_final: bool


class NegotiationResult(BaseModel):
    """The transcript plus the agreed price. Persuasion is not part of the output."""

    product_id: uuid.UUID
    product_name: str
    merchant_name: str
    status: NegotiationStatus
    rounds_used: int
    max_rounds: int
    quantity: int
    list_price: int
    list_price_display: str
    agreed_unit_price: int | None = None
    agreed_total: int | None = None
    agreed_total_display: str | None = None
    savings: int = 0
    savings_percent: float = Field(default=0, ge=0, le=100)
    reason: str
    rounds: list[NegotiationRound]
