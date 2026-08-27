"""Bounded buyer/merchant negotiation.

The loop is the safety property. It runs at most `max_negotiation_rounds` (a row in the
`policies` table, not a constant here), the buyer never offers above its budget, the
merchant never prices below its floor, and an agreement outside either bound is rejected
rather than "rounded into" acceptability. Nothing here talks to a model: concessions are
a fixed schedule, so the same inputs always produce the same transcript.
"""

from __future__ import annotations

from decimal import ROUND_FLOOR, Decimal

from sqlalchemy.orm import Session

from app.core.money import format_inr
from app.models.enums import AgentName
from app.models.transaction import Negotiation
from app.schemas.negotiation import (
    NegotiationRequest,
    NegotiationResult,
    NegotiationRound,
    NegotiationStatus,
)
from app.schemas.quote import QuoteDecision, QuoteRequest
from app.services import merchant as merchant_service
from app.services import policy_config

MAX_ROUNDS_POLICY_KEY = "max_negotiation_rounds"
DEFAULT_MAX_ROUNDS = 3
# A hard ceiling independent of configuration: no policy row can turn the loop unbounded.
ABSOLUTE_MAX_ROUNDS = 5

# The buyer opens below its ceiling and gives ground on a fixed schedule.
OPENING_RATIO = Decimal("0.88")
BUYER_CONCESSION = {1: Decimal("0.0"), 2: Decimal("0.5"), 3: Decimal("0.85")}
FINAL_BUYER_CONCESSION = Decimal("1.0")


def max_rounds_for(session: Session) -> int:
    configured = policy_config.get_count(session, MAX_ROUNDS_POLICY_KEY, DEFAULT_MAX_ROUNDS)
    return max(1, min(configured, ABSOLUTE_MAX_ROUNDS))


def _buyer_offer(ceiling: int, round_number: int) -> int:
    opening = int(
        (Decimal(ceiling) * OPENING_RATIO).quantize(Decimal("1"), rounding=ROUND_FLOOR)
    )
    ratio = BUYER_CONCESSION.get(round_number, FINAL_BUYER_CONCESSION)
    gap = Decimal(ceiling - opening)
    offer = Decimal(opening) + gap * ratio
    return min(int(offer.quantize(Decimal("1"), rounding=ROUND_FLOOR)), ceiling)


def negotiate(session: Session, request: NegotiationRequest) -> NegotiationResult:
    product = merchant_service.load_product(session, request.product_id)
    limit = max_rounds_for(session)
    # The buyer will never pay above its budget, and there is no point offering above list.
    ceiling = min(request.budget_max or product.list_price, product.list_price)

    rounds: list[NegotiationRound] = []
    status = NegotiationStatus.NO_AGREEMENT
    reason = "Merchant did not come down to the buyer's ceiling."
    agreed: int | None = None

    best_counter: int | None = None

    for round_number in range(1, limit + 1):
        offer = _buyer_offer(ceiling, round_number)
        # Never bid past a price already on the table: if this round's scheduled offer
        # has caught up with the merchant's best counter, take the counter instead.
        if best_counter is not None and offer >= best_counter:
            agreed = best_counter
            break
        quote = merchant_service.build_quote(
            session,
            QuoteRequest(
                product_id=product.id,
                quantity=request.quantity,
                offered_unit_price=offer,
                round_number=round_number,
            ),
        )
        rounds.append(
            NegotiationRound(
                round_number=round_number,
                buyer_offer=offer,
                buyer_offer_display=format_inr(offer),
                merchant_decision=quote.decision,
                merchant_price=quote.unit_price,
                merchant_price_display=quote.unit_price_display,
                merchant_rationale=quote.rationale,
                is_final=quote.is_final,
            )
        )

        if quote.decision is QuoteDecision.REJECT:
            status = NegotiationStatus.UNAVAILABLE
            reason = quote.rationale
            break

        if quote.decision is QuoteDecision.ACCEPT:
            agreed = quote.unit_price
            break

        # A counter is worth taking only if it is inside the buyer's ceiling, and only
        # once the merchant says it will not move again — otherwise keep negotiating.
        best_counter = (
            quote.unit_price if best_counter is None else min(best_counter, quote.unit_price)
        )
        if quote.unit_price <= ceiling and (quote.is_final or round_number == limit):
            agreed = quote.unit_price
            break

    if agreed is not None:
        if agreed > ceiling:
            status = NegotiationStatus.BUDGET_EXCEEDED
            reason = "Merchant's best price is above the buyer's budget."
            agreed = None
        else:
            status = NegotiationStatus.AGREED
            reason = f"Agreed after {len(rounds)} round(s)."
    elif status is NegotiationStatus.NO_AGREEMENT and rounds:
        last = rounds[-1]
        if last.merchant_price > ceiling:
            status = NegotiationStatus.BUDGET_EXCEEDED
            reason = "Merchant's best price is above the buyer's budget."

    if request.transaction_id is not None:
        _persist(session, request, rounds, agreed)

    savings = product.list_price - agreed if agreed is not None else 0
    savings_percent = (
        float(round((Decimal(savings) / Decimal(product.list_price)) * 100, 2))
        if agreed is not None and product.list_price
        else 0.0
    )
    total = agreed * request.quantity if agreed is not None else None

    return NegotiationResult(
        product_id=product.id,
        product_name=product.name,
        merchant_name=product.merchant.name,
        status=status,
        rounds_used=len(rounds),
        max_rounds=limit,
        quantity=request.quantity,
        list_price=product.list_price,
        list_price_display=format_inr(product.list_price),
        agreed_unit_price=agreed,
        agreed_total=total,
        agreed_total_display=format_inr(total) if total is not None else None,
        savings=savings * request.quantity if agreed is not None else 0,
        savings_percent=savings_percent,
        reason=reason,
        rounds=rounds,
    )


def _persist(
    session: Session,
    request: NegotiationRequest,
    rounds: list[NegotiationRound],
    agreed: int | None,
) -> None:
    """Write the transcript. Each round is two rows: what was asked, what was answered."""
    for entry in rounds:
        session.add(
            Negotiation(
                transaction_id=request.transaction_id,
                round_number=entry.round_number,
                agent=AgentName.BUYER_AGENT,
                offer=entry.buyer_offer,
                reason="Buyer offer for this round.",
                accepted=False,
            )
        )
        session.add(
            Negotiation(
                transaction_id=request.transaction_id,
                round_number=entry.round_number,
                agent=AgentName.MERCHANT_AGENT,
                counter_offer=entry.merchant_price,
                reason=entry.merchant_rationale,
                accepted=agreed is not None and entry is rounds[-1],
            )
        )
    session.flush()
