"""Deterministic product discovery.

Everything here is ordinary SQL and arithmetic. An agent may propose the search
fields, but filtering, scoring and ordering are code, so the same query always
returns the same catalogue rows in the same order.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.money import format_inr
from app.models.catalog import Merchant, Product
from app.schemas.discovery import (
    DiscoveryResult,
    MerchantSummary,
    ProductMatch,
    ProductQuery,
)

# Scoring weights. They sum to 1 so match_score stays in [0, 1].
WEIGHT_BUDGET_FIT = 0.30
WEIGHT_RATING = 0.35
WEIGHT_DELIVERY = 0.20
WEIGHT_MERCHANT_TRUST = 0.15

# A delivery promise at or beyond this many days scores zero.
DELIVERY_HORIZON_DAYS = 10

# Rows pulled out of SQL for scoring. Bounded so a broad query stays cheap.
CANDIDATE_WINDOW = 200


def _base_query(query: ProductQuery) -> Select[tuple[Product]]:
    statement = (
        select(Product).join(Merchant, Product.merchant_id == Merchant.id).options(
            joinedload(Product.merchant)
        )
    )
    conditions: list[ColumnElement[bool]] = []

    if query.category:
        conditions.append(Product.category.ilike(query.category))
    if query.max_price is not None:
        conditions.append(Product.list_price <= query.max_price)
    if query.min_price is not None:
        conditions.append(Product.list_price >= query.min_price)
    if query.max_delivery_days is not None:
        conditions.append(Product.delivery_days <= query.max_delivery_days)
    if query.min_rating is not None:
        conditions.append(Product.rating >= query.min_rating)
    if query.require_in_stock:
        conditions.append(Product.stock_quantity > 0)
    if query.require_online_merchant:
        conditions.append(Merchant.is_online.is_(True))
    if query.size:
        # Sizes live in the JSONB attributes blob as a list, e.g. {"sizes": [7, 8, 9]}.
        # `@>` matches when that list contains the requested size.
        conditions.append(Product.attributes.contains({"sizes": [_size_value(query.size)]}))
    for keyword in query.keywords:
        pattern = f"%{keyword}%"
        conditions.append(
            or_(
                Product.name.ilike(pattern),
                Product.description.ilike(pattern),
                Product.category.ilike(pattern),
            )
        )

    if conditions:
        statement = statement.where(and_(*conditions))
    return statement


def _size_value(size: str) -> int | float | str:
    """Sizes are stored as numbers where they are numeric (8) and strings otherwise ("XL")."""
    try:
        return float(size) if "." in size else int(size)
    except ValueError:
        return size


def _score(product: Product, query: ProductQuery) -> tuple[float, list[str]]:
    reasons: list[str] = []

    if query.max_price:
        # Being inside the budget is what matters; spare headroom is a mild tiebreaker,
        # so a cheap poor-quality item does not outrank a good one the customer can afford.
        headroom = (query.max_price - product.list_price) / query.max_price
        budget_fit = 0.7 + 0.3 * min(max(headroom, 0.0), 1.0)
        if product.list_price <= query.max_price:
            reasons.append(f"{format_inr(product.list_price)} is within budget")
    else:
        budget_fit = 0.5

    rating = float(product.rating)
    rating_fit = min(max(rating / 5.0, 0.0), 1.0)
    if rating >= 4.5:
        reasons.append(f"Highly rated ({rating})")

    delivery_fit = max(0.0, (DELIVERY_HORIZON_DAYS - product.delivery_days) / DELIVERY_HORIZON_DAYS)
    if product.delivery_days <= 3:
        reasons.append(f"Delivers in {product.delivery_days} days")

    merchant = product.merchant
    trust = 0.6 if merchant.is_verified else 0.2
    trust += 0.4 * min(max((float(merchant.rating) - 3.0) / 2.0, 0.0), 1.0)
    trust = min(trust, 1.0)
    if merchant.is_verified:
        reasons.append(f"Verified merchant: {merchant.name}")
    if product.is_negotiable:
        reasons.append("Merchant accepts negotiation")

    score = (
        WEIGHT_BUDGET_FIT * budget_fit
        + WEIGHT_RATING * rating_fit
        + WEIGHT_DELIVERY * delivery_fit
        + WEIGHT_MERCHANT_TRUST * trust
    )
    return round(score, 4), reasons


def _to_match(product: Product, query: ProductQuery) -> ProductMatch:
    score, reasons = _score(product, query)
    merchant = product.merchant
    # min_acceptable_price is intentionally absent: the negotiation floor is never
    # exposed to the buyer side or to any LLM.
    return ProductMatch(
        id=product.id,
        name=product.name,
        category=product.category,
        description=product.description,
        attributes=dict(product.attributes),
        list_price=product.list_price,
        list_price_display=format_inr(product.list_price),
        stock_quantity=product.stock_quantity,
        delivery_days=product.delivery_days,
        is_negotiable=product.is_negotiable,
        rating=float(product.rating),
        merchant=MerchantSummary(
            id=merchant.id,
            name=merchant.name,
            is_verified=merchant.is_verified,
            is_online=merchant.is_online,
            rating=float(merchant.rating),
        ),
        match_score=score,
        match_reasons=reasons,
    )


def search_products(session: Session, query: ProductQuery) -> DiscoveryResult:
    query = query.validated()
    statement = _base_query(query)

    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0

    # Filtering happens in SQL; scoring happens here, over a bounded candidate window.
    # Ordering by id as the final key keeps results stable across identical scores.
    candidates = (
        session.scalars(
            statement.order_by(Product.rating.desc(), Product.list_price.asc(), Product.id.asc())
            .limit(CANDIDATE_WINDOW)
        )
        .unique()
        .all()
    )

    matches = [_to_match(product, query) for product in candidates]
    matches.sort(key=lambda match: (-match.match_score, match.list_price, str(match.id)))
    return DiscoveryResult(query=query, total_candidates=total, results=matches[: query.limit])


def get_product(session: Session, product_id: object) -> ProductMatch | None:
    product = session.scalars(
        select(Product).options(joinedload(Product.merchant)).where(Product.id == product_id)
    ).first()
    if product is None:
        return None
    return _to_match(product, ProductQuery())


def list_categories(session: Session) -> list[str]:
    return list(session.scalars(select(Product.category).distinct().order_by(Product.category)))
