from __future__ import annotations

import uuid

from pydantic import BaseModel, Field, field_validator

MAX_RESULTS = 20


class ProductQuery(BaseModel):
    """A structured, validated product search.

    Discovery is deliberately structured: an agent may *propose* these fields, but the
    search itself is plain SQL over validated values. No free-form query ever reaches
    the database.
    """

    category: str | None = Field(default=None, max_length=80)
    keywords: list[str] = Field(default_factory=list)
    max_price: int | None = Field(default=None, ge=0, description="Inclusive budget cap in paise")
    min_price: int | None = Field(default=None, ge=0, description="Inclusive floor in paise")
    size: str | None = Field(default=None, max_length=16)
    max_delivery_days: int | None = Field(default=None, ge=1, le=60)
    min_rating: float | None = Field(default=None, ge=0, le=5)
    require_in_stock: bool = True
    require_online_merchant: bool = True
    limit: int = Field(default=5, ge=1, le=MAX_RESULTS)

    @field_validator("keywords")
    @classmethod
    def _clean_keywords(cls, value: list[str]) -> list[str]:
        cleaned = [word.strip() for word in value if word.strip()]
        if len(cleaned) > 8:
            raise ValueError("At most 8 keywords are supported.")
        if any(len(word) > 40 for word in cleaned):
            raise ValueError("Keywords must be 40 characters or fewer.")
        return cleaned

    @field_validator("category", "size")
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None

    def validated(self) -> ProductQuery:
        """Reject internally inconsistent budgets rather than silently returning nothing."""
        if self.min_price is not None and self.max_price is not None:
            if self.min_price > self.max_price:
                raise ValueError("min_price cannot exceed max_price.")
        return self


class MerchantSummary(BaseModel):
    id: uuid.UUID
    name: str
    is_verified: bool
    is_online: bool
    rating: float


class ProductMatch(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    description: str
    attributes: dict[str, object]
    list_price: int = Field(description="Paise")
    list_price_display: str
    stock_quantity: int
    delivery_days: int
    is_negotiable: bool
    rating: float
    merchant: MerchantSummary
    match_score: float = Field(ge=0, le=1)
    match_reasons: list[str]


class DiscoveryResult(BaseModel):
    query: ProductQuery
    total_candidates: int
    results: list[ProductMatch]
