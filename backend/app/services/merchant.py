"""Merchant-side pricing. Deterministic, and the only place the price floor lives.

Two numbers bound every quote: the product's `min_acceptable_price` and the merchant's
`max_discount_percent`. The binding one is whichever is higher, and no code path in
Razoriel prices below it — not on the last round, not for a large quantity, not because
a buyer asked nicely. The floor is computed here, used here, and never serialised.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.money import format_inr
from app.models.catalog import Merchant, Product
from app.schemas.quote import Quote, QuoteDecision, QuoteRequest

# How much of the list-to-floor gap the merchant will concede on each round. The last
# entry is the cap: further rounds do not unlock a better price.
ROUND_CONCESSION = {1: Decimal("0.5"), 2: Decimal("0.8"), 3: Decimal("1.0")}
FINAL_CONCESSION = Decimal("1.0")


class ProductUnavailable(LookupError):
    """The product does not exist, or cannot be sold in the requested quantity."""


@dataclass(frozen=True)
class MerchantConstraints:
    """Backend-only. Never returned by an API and never shown to a model."""

    list_price: int
    floor_price: int
    auto_accept_price: int
    is_negotiable: bool


def constraints_for(product: Product) -> MerchantConstraints:
    merchant = product.merchant
    discount_floor = _apply_discount(product.list_price, merchant.max_discount_percent)
    # The tighter of the two limits wins.
    floor = max(product.min_acceptable_price, discount_floor)
    floor = min(floor, product.list_price)
    return MerchantConstraints(
        list_price=product.list_price,
        floor_price=floor,
        auto_accept_price=_apply_discount(
            product.list_price, merchant.auto_accept_discount_percent
        ),
        is_negotiable=product.is_negotiable,
    )


def _apply_discount(price: int, percent: int) -> int:
    """Discounted price in paise, rounded up so rounding never favours the buyer."""
    reduced = Decimal(price) * (Decimal(100 - percent) / Decimal(100))
    return int(reduced.quantize(Decimal("1"), rounding=ROUND_CEILING))


def _counter_price(constraints: MerchantConstraints, round_number: int) -> int:
    ratio = ROUND_CONCESSION.get(round_number, FINAL_CONCESSION)
    gap = Decimal(constraints.list_price - constraints.floor_price)
    conceded = Decimal(constraints.list_price) - (gap * ratio)
    price = int(conceded.quantize(Decimal("1"), rounding=ROUND_CEILING))
    return max(price, constraints.floor_price)


def load_product(session: Session, product_id: uuid.UUID) -> Product:
    statement = (
        select(Product)
        .options(joinedload(Product.merchant))
        .where(Product.id == product_id)
    )
    product = session.execute(statement).scalar_one_or_none()
    if product is None:
        raise ProductUnavailable("Product not found.")
    return product


def build_quote(session: Session, request: QuoteRequest) -> Quote:
    product = load_product(session, request.product_id)
    merchant: Merchant = product.merchant
    constraints = constraints_for(product)

    if not merchant.is_online or product.stock_quantity < request.quantity:
        return _quote(
            product,
            request,
            decision=QuoteDecision.REJECT,
            unit_price=product.list_price,
            is_final=True,
            rationale=(
                "Merchant is offline."
                if not merchant.is_online
                else f"Only {product.stock_quantity} unit(s) in stock."
            ),
        )

    if request.offered_unit_price is None:
        return _quote(
            product,
            request,
            decision=QuoteDecision.QUOTE,
            unit_price=constraints.list_price,
            is_final=not constraints.is_negotiable,
            rationale="List price for the requested quantity.",
        )

    offer = request.offered_unit_price

    if not constraints.is_negotiable:
        decision = QuoteDecision.ACCEPT if offer >= constraints.list_price else QuoteDecision.REJECT
        return _quote(
            product,
            request,
            decision=decision,
            unit_price=constraints.list_price,
            is_final=True,
            rationale="This product is sold at list price only.",
        )

    if offer >= constraints.auto_accept_price:
        # Never bill above what the buyer offered, and never above list.
        accepted = min(offer, constraints.list_price)
        return _quote(
            product,
            request,
            decision=QuoteDecision.ACCEPT,
            unit_price=accepted,
            is_final=True,
            rationale="Offer is within the merchant's auto-accept discount band.",
        )

    counter = _counter_price(constraints, request.round_number)
    if offer >= counter:
        return _quote(
            product,
            request,
            decision=QuoteDecision.ACCEPT,
            unit_price=offer,
            is_final=True,
            rationale="Offer meets the merchant's position for this round.",
        )

    is_final = counter <= constraints.floor_price
    return _quote(
        product,
        request,
        decision=QuoteDecision.COUNTER,
        unit_price=counter,
        is_final=is_final,
        rationale=(
            "Best and final price for this product."
            if is_final
            else "Counter-offer for this round."
        ),
    )


def _quote(
    product: Product,
    request: QuoteRequest,
    *,
    decision: QuoteDecision,
    unit_price: int,
    is_final: bool,
    rationale: str,
) -> Quote:
    constraints = constraints_for(product)
    # Belt and braces: whatever the branch above computed, a sellable price is never
    # below the floor.
    if decision in (QuoteDecision.ACCEPT, QuoteDecision.COUNTER):
        unit_price = max(unit_price, constraints.floor_price)
    total = unit_price * request.quantity
    discount = (
        (Decimal(product.list_price - unit_price) / Decimal(product.list_price)) * 100
        if product.list_price
        else Decimal(0)
    )
    return Quote(
        product_id=product.id,
        product_name=product.name,
        merchant_name=product.merchant.name,
        decision=decision,
        round_number=request.round_number,
        quantity=request.quantity,
        unit_price=unit_price,
        unit_price_display=format_inr(unit_price),
        total_price=total,
        total_price_display=format_inr(total),
        list_price=product.list_price,
        discount_percent=float(round(max(discount, Decimal(0)), 2)),
        delivery_days=product.delivery_days,
        is_final=is_final,
        rationale=rationale,
    )
