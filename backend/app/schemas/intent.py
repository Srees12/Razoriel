from __future__ import annotations

from pydantic import BaseModel, Field

from app.schemas.discovery import DiscoveryResult, ProductQuery

MAX_REQUEST_CHARS = 500


class BuyerRequest(BaseModel):
    """Raw natural-language input from the customer."""

    text: str = Field(min_length=1, max_length=MAX_REQUEST_CHARS)


class PurchaseIntent(BaseModel):
    """What the customer asked for, as structured data.

    This is the Buyer Agent's *entire* output surface. It describes a wish, not an
    action: there is deliberately no field here that can move money, name a payee, or
    authorise anything. Downstream stages read these fields and apply their own limits.
    """

    raw_text: str
    category: str | None = None
    keywords: list[str] = Field(default_factory=list)
    max_price: int | None = Field(default=None, description="Budget cap in paise")
    size: str | None = None
    quantity: int = Field(default=1, ge=1, le=10)
    max_delivery_days: int | None = Field(default=None, ge=1, le=60)
    confidence: float = Field(ge=0, le=1)
    parser: str = Field(description="rule_based or llm_assisted")
    missing_fields: list[str] = Field(default_factory=list)
    clarification: str | None = None

    @property
    def is_actionable(self) -> bool:
        """Discovery needs a category.

        Leftover keywords alone are too weak a signal — "buy me something nice" would
        otherwise search for "nice" and return an arbitrary product. Ask instead.
        """
        return self.category is not None

    def to_product_query(self, limit: int = 5) -> ProductQuery:
        return ProductQuery(
            category=self.category,
            keywords=self.keywords,
            max_price=self.max_price,
            size=self.size,
            max_delivery_days=self.max_delivery_days,
            limit=limit,
        )


class BuyerIntentResponse(BaseModel):
    intent: PurchaseIntent
    discovery: DiscoveryResult | None = None
