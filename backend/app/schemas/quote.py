from __future__ import annotations

import uuid
from enum import StrEnum

from pydantic import BaseModel, Field

MAX_QUANTITY = 10


class QuoteDecision(StrEnum):
    QUOTE = "QUOTE"
    ACCEPT = "ACCEPT"
    COUNTER = "COUNTER"
    REJECT = "REJECT"


class QuoteRequest(BaseModel):
    """A buyer-side ask. `offered_unit_price` is what the buyer proposes, in paise."""

    product_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=MAX_QUANTITY)
    offered_unit_price: int | None = Field(default=None, ge=1)
    round_number: int = Field(default=1, ge=1, le=5)


class Quote(BaseModel):
    """The merchant's reply, and the only merchant pricing data the buyer ever sees.

    There is deliberately no floor, no `max_discount_percent` and no headroom field: a
    buyer (or a model acting for one) cannot negotiate against a number it never gets.
    """

    product_id: uuid.UUID
    product_name: str
    merchant_name: str
    decision: QuoteDecision
    round_number: int
    quantity: int
    unit_price: int = Field(description="Paise, per unit")
    unit_price_display: str
    total_price: int = Field(description="Paise, unit_price * quantity")
    total_price_display: str
    list_price: int
    discount_percent: float = Field(ge=0, le=100)
    delivery_days: int
    is_final: bool = Field(description="True when the merchant will not move further")
    rationale: str
