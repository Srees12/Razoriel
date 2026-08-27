"""Generate Razoriel's SYNTHETIC dataset.

Every row created here is synthetic data produced by this script. It is not
Razorpay production data and does not describe real people or merchants.

Usage:
    python -m scripts.seed                 # full dataset
    python -m scripts.seed --scale small   # quick dataset for development
    python -m scripts.seed --reset         # wipe generated data first
"""

from __future__ import annotations

import argparse
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.money import rupees_to_paise
from app.db.session import SessionLocal
from app.models import (
    AgentEvent,
    AgentName,
    Customer,
    EventStatus,
    Merchant,
    Negotiation,
    Order,
    OrderStatus,
    Payment,
    PaymentProvider,
    PaymentStatus,
    Policy,
    Product,
    RiskAssessment,
    RiskDecision,
    RiskLevel,
    Transaction,
    TransactionStatus,
    User,
    UserRole,
)

RANDOM_SEED = 20260101

DEFAULT_POLICIES: list[dict[str, object]] = [
    {
        "key": "autonomous_limit",
        "value": {"amount": rupees_to_paise(5_000), "currency": "INR"},
        "description": "Maximum amount an agent may pay without human approval.",
    },
    {
        "key": "high_value_limit",
        "value": {"amount": rupees_to_paise(25_000), "currency": "INR"},
        "description": "Above this amount a transaction is always treated as high value.",
    },
    {
        "key": "max_payment_retries",
        "value": {"count": 2},
        "description": "Automatic payment retries allowed before escalating to a human.",
    },
    {
        "key": "max_negotiation_rounds",
        "value": {"count": 3},
        "description": "Maximum buyer/merchant negotiation rounds per transaction.",
    },
    {
        "key": "risk_thresholds",
        "value": {"medium": 0.4, "high": 0.7},
        "description": "Risk score boundaries between LOW, MEDIUM and HIGH.",
    },
]

MERCHANT_NAMES = [
    "Stride Athletics",
    "Northline Electronics",
    "Kaveri Home Goods",
    "Peak Outfitters",
    "Bluefin Audio",
    "Meridian Computers",
    "Anantha Traders",
    "Copper Kitchenware",
    "Lumen Lighting",
    "Trailmark Sports",
    "Vertex Mobiles",
    "Saffron Apparel",
    "Corewave Peripherals",
    "Harbour Books",
    "Ironclad Fitness",
    "Palette Stationery",
    "Nimbus Travel Gear",
    "Grove Organics",
    "Quartz Watches",
    "Halcyon Furniture",
]

CATEGORIES: dict[str, tuple[list[str], int, int]] = {
    # category: (product name stems, min list price INR, max list price INR)
    "running shoes": (
        ["Velocity Runner", "Trail Blazer", "Featherstep", "Marathon Pro"],
        2500,
        9000,
    ),
    "headphones": (["Quietwave", "Studio Monitor", "Commute ANC", "Bass Pilot"], 1500, 24000),
    "laptop": (["Meridian Dev", "Corewave Studio", "Vertex Ultra", "Northline Pro"], 42000, 165000),
    "smartphone": (["Vertex One", "Nimbus Mini", "Halo Max"], 12000, 89000),
    "backpack": (["Trailmark Daypack", "Nimbus Commuter", "Peak Hauler"], 1200, 7500),
    "smartwatch": (["Quartz Pulse", "Vertex Band", "Halcyon Track"], 3000, 42000),
    "kitchenware": (["Copper Wok", "Anantha Pressure Cooker", "Grove Chopping Set"], 800, 12000),
    "office chair": (["Halcyon Ergo", "Vertex Task", "Meridian Recline"], 6500, 38000),
    "monitor": (["Corewave 27", "Northline 4K", "Vertex Curve"], 9000, 72000),
    "fitness equipment": (["Ironclad Kettlebell", "Peak Rowing", "Trailmark Mat"], 900, 45000),
}

CITIES = [
    "Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune", "Kolkata",
    "Ahmedabad", "Jaipur", "Kochi", "Indore", "Lucknow",
]

FIRST_NAMES = [
    "Aarav", "Ananya", "Rohan", "Meera", "Kabir", "Isha", "Vikram", "Sneha",
    "Arjun", "Divya", "Nikhil", "Priya", "Rahul", "Tara", "Aditya", "Nisha",
]
LAST_NAMES = [
    "Sharma", "Iyer", "Reddy", "Nair", "Patel", "Bose", "Khanna", "Menon",
    "Joshi", "Rao", "Gupta", "Verma",
]

FAILURE_MODES = [
    ("GATEWAY_TIMEOUT", "Payment gateway did not respond within the timeout window."),
    ("INSUFFICIENT_FUNDS", "Issuing bank declined the payment for insufficient funds."),
    ("NETWORK_ERROR", "Temporary network error while contacting the payment gateway."),
    ("CARD_DECLINED", "Issuing bank declined the card."),
]


@dataclass(frozen=True)
class Scale:
    customers: int
    merchants: int
    products: int
    transactions: int


SCALES = {
    "small": Scale(customers=50, merchants=8, products=60, transactions=300),
    "full": Scale(customers=1_000, merchants=20, products=500, transactions=10_000),
}


def _reset(session: Session) -> None:
    """Remove generated data. Order respects foreign keys."""
    session.execute(delete(Transaction))
    session.execute(delete(Product))
    session.execute(delete(Merchant))
    session.execute(delete(Customer))
    session.execute(delete(User))
    session.execute(delete(Policy))
    session.commit()


def seed_policies(session: Session) -> None:
    existing = {policy.key for policy in session.query(Policy).all()}
    for policy in DEFAULT_POLICIES:
        if policy["key"] in existing:
            continue
        session.add(Policy(**policy))
    session.commit()


def seed_merchants(session: Session, rng: random.Random, count: int) -> list[Merchant]:
    merchants: list[Merchant] = []
    for index, name in enumerate(MERCHANT_NAMES[:count]):
        merchants.append(
            Merchant(
                name=name,
                slug=name.lower().replace(" ", "-"),
                # A few unverified merchants exist so risk scoring has something to bite on;
                # the merchants the scripted demo uses (the first few) stay verified.
                is_verified=index < 3 or index % 7 != 0,
                is_online=True,
                rating=round(rng.uniform(3.4, 4.9), 1),
                merchant_since=date(rng.randint(2015, 2024), rng.randint(1, 12), 1),
                max_discount_percent=rng.choice([5, 8, 10, 12, 15]),
                auto_accept_discount_percent=rng.choice([2, 3, 4]),
                default_delivery_days=rng.choice([2, 3, 4, 5, 7]),
            )
        )
    session.add_all(merchants)
    session.commit()
    return merchants


def _demo_products(merchants: list[Merchant]) -> list[Product]:
    """Deterministic products the scripted demo relies on."""
    stride = next(m for m in merchants if m.name == "Stride Athletics")
    meridian = next((m for m in merchants if m.name == "Meridian Computers"), merchants[-1])
    return [
        Product(
            merchant_id=stride.id,
            name="Velocity Runner X",
            category="running shoes",
            description="Neutral daily trainer with a responsive foam midsole.",
            attributes={"sizes": [7, 8, 9, 10], "colour": "graphite", "weight_g": 245},
            list_price=rupees_to_paise(4_800),
            min_acceptable_price=rupees_to_paise(4_500),
            stock_quantity=42,
            delivery_days=3,
            is_negotiable=True,
            rating=4.6,
        ),
        Product(
            merchant_id=stride.id,
            name="Trail Blazer GT",
            category="running shoes",
            description="Trail shoe with an aggressive outsole and rock plate.",
            attributes={"sizes": [8, 9, 10, 11], "colour": "olive", "weight_g": 290},
            list_price=rupees_to_paise(4_950),
            min_acceptable_price=rupees_to_paise(4_700),
            stock_quantity=18,
            delivery_days=5,
            is_negotiable=True,
            rating=4.3,
        ),
        Product(
            merchant_id=stride.id,
            name="Featherstep Lite",
            category="running shoes",
            description="Lightweight tempo trainer for race day.",
            attributes={"sizes": [7, 8, 9], "colour": "white", "weight_g": 205},
            list_price=rupees_to_paise(4_300),
            min_acceptable_price=rupees_to_paise(4_150),
            stock_quantity=7,
            delivery_days=2,
            is_negotiable=True,
            rating=4.1,
        ),
        Product(
            merchant_id=meridian.id,
            name="Meridian Dev 14",
            category="laptop",
            description="14-inch developer laptop, 32 GB RAM, 1 TB NVMe.",
            attributes={"ram_gb": 32, "storage_gb": 1024, "cpu": "8-core"},
            list_price=rupees_to_paise(72_000),
            min_acceptable_price=rupees_to_paise(65_000),
            stock_quantity=11,
            delivery_days=4,
            is_negotiable=True,
            rating=4.7,
        ),
    ]


def seed_products(
    session: Session, rng: random.Random, merchants: list[Merchant], count: int
) -> list[Product]:
    products = _demo_products(merchants)
    categories = list(CATEGORIES.items())
    for index in range(max(count - len(products), 0)):
        category, (stems, low, high) = categories[index % len(categories)]
        merchant = rng.choice(merchants)
        list_price = rupees_to_paise(rng.randrange(low, high, 50))
        floor_percent = rng.uniform(0.86, 0.97)
        products.append(
            Product(
                merchant_id=merchant.id,
                name=f"{rng.choice(stems)} {rng.choice(['S', 'X', 'Pro', 'Air', 'Neo'])}{index}",
                category=category,
                description=f"Synthetic catalogue entry for {category}.",
                attributes={"sizes": [7, 8, 9, 10]} if "shoes" in category else {},
                list_price=list_price,
                min_acceptable_price=int(list_price * floor_percent),
                stock_quantity=rng.choice([0, 3, 12, 25, 60, 140]),
                delivery_days=rng.choice([2, 3, 4, 5, 7, 10]),
                is_negotiable=rng.random() > 0.15,
                rating=round(rng.uniform(3.0, 5.0), 1),
            )
        )
    session.add_all(products)
    session.commit()
    return products


def seed_customers(session: Session, rng: random.Random, count: int) -> list[Customer]:
    users: list[User] = []
    customers: list[Customer] = []
    for index in range(count):
        name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
        user = User(
            id=uuid.uuid4(),
            email=f"customer{index}@synthetic.razoriel.test",
            full_name=name,
            role=UserRole.CUSTOMER,
        )
        users.append(user)
        customers.append(
            Customer(
                user_id=user.id,
                city=rng.choice(CITIES),
                account_age_days=rng.randint(3, 2_200),
                average_transaction_amount=rupees_to_paise(rng.randrange(800, 18_000, 100)),
                total_transactions=rng.randint(0, 120),
                failed_payment_count=rng.choices([0, 1, 2, 3], weights=[70, 18, 8, 4])[0],
            )
        )
    session.add_all(users)
    session.add_all(customers)
    session.commit()
    return customers


def _risk_for(
    rng: random.Random, amount: int, customer: Customer
) -> tuple[float, RiskLevel, RiskDecision, list[str]]:
    baseline = max(customer.average_transaction_amount, 1)
    ratio = amount / baseline
    score = min(0.05 + 0.18 * ratio + 0.08 * customer.failed_payment_count, 0.99)
    score = round(min(max(score + rng.uniform(-0.05, 0.05), 0.01), 0.99), 3)
    if score >= 0.7:
        level, decision = RiskLevel.HIGH, RiskDecision.BLOCK
        reasons = [
            "Transaction significantly exceeds the customer's historical average",
            "Elevated recent failed payment count",
        ]
    elif score >= 0.4:
        level, decision = RiskLevel.MEDIUM, RiskDecision.REVIEW
        reasons = ["Amount is above the customer's typical spending band"]
    else:
        level, decision = RiskLevel.LOW, RiskDecision.APPROVE
        reasons = [
            "Amount is consistent with customer history",
            "No abnormal transaction velocity",
        ]
    return score, level, decision, reasons


def seed_transactions(
    session: Session,
    rng: random.Random,
    customers: list[Customer],
    products: list[Product],
    count: int,
) -> None:
    now = datetime.now(UTC)
    batch: list[Transaction] = []

    for index in range(count):
        customer = rng.choice(customers)
        product = rng.choice(products)
        created_at = now - timedelta(minutes=rng.randint(0, 60 * 24 * 90))

        original = product.list_price
        negotiated = original
        negotiations: list[Negotiation] = []
        if product.is_negotiable and rng.random() < 0.55:
            floor = product.min_acceptable_price
            negotiated = rng.randrange(floor, original + 1, 50)
            buyer_offer = max(int(negotiated * 0.94), floor - rupees_to_paise(200))
            negotiations = [
                Negotiation(
                    round_number=1,
                    agent=AgentName.BUYER_AGENT,
                    offer=buyer_offer,
                    reason="Opening offer derived from the customer's budget.",
                    created_at=created_at,
                ),
                Negotiation(
                    round_number=1,
                    agent=AgentName.MERCHANT_AGENT,
                    counter_offer=negotiated,
                    reason="Counter-offer respects the merchant's minimum acceptable price.",
                    accepted=True,
                    created_at=created_at,
                ),
            ]

        score, level, decision, reasons = _risk_for(rng, negotiated, customer)
        approval_required = negotiated > rupees_to_paise(5_000) and level is not RiskLevel.HIGH

        transaction = Transaction(
            customer_id=customer.id,
            merchant_id=product.merchant_id,
            product_id=product.id,
            request_text=f"Find me a {product.category} within budget.",
            requirements={"category": product.category, "budget_max": original},
            original_amount=original,
            negotiated_amount=negotiated,
            budget_max=int(original * rng.uniform(1.0, 1.2)),
            risk_score=score,
            risk_level=level,
            approval_required=approval_required,
            is_synthetic=True,
            created_at=created_at,
            updated_at=created_at,
        )
        transaction.negotiations = negotiations
        transaction.risk_assessments = [
            RiskAssessment(
                risk_score=score,
                risk_level=level,
                decision=decision,
                reasons=reasons,
                features={
                    "amount": negotiated,
                    "customer_average_amount": customer.average_transaction_amount,
                    "failed_payment_count": customer.failed_payment_count,
                },
                created_at=created_at,
            )
        ]

        if level is RiskLevel.HIGH:
            transaction.status = TransactionStatus.BLOCKED
            transaction.payments = []
        else:
            attempts: list[Payment] = []
            failed_first = rng.random() < 0.18
            if failed_first:
                code, reason = rng.choice(FAILURE_MODES)
                attempts.append(
                    Payment(
                        attempt_number=1,
                        amount=negotiated,
                        status=PaymentStatus.FAILED,
                        provider=PaymentProvider.LOCAL_SIMULATION,
                        idempotency_key=f"seed-{index}-1",
                        failure_code=code,
                        failure_reason=reason,
                        created_at=created_at,
                    )
                )
            recovered = not failed_first or rng.random() < 0.62
            if recovered:
                attempts.append(
                    Payment(
                        attempt_number=len(attempts) + 1,
                        amount=negotiated,
                        status=PaymentStatus.SUCCESS,
                        provider=PaymentProvider.LOCAL_SIMULATION,
                        idempotency_key=f"seed-{index}-{len(attempts) + 1}",
                        provider_payment_id=f"pay_sim_{index:06d}",
                        created_at=created_at,
                    )
                )
                transaction.status = TransactionStatus.COMPLETED
                transaction.order = Order(
                    order_number=f"RZL-{index:06d}",
                    amount=negotiated,
                    status=OrderStatus.REFUNDED if rng.random() < 0.03 else OrderStatus.CONFIRMED,
                    expected_delivery_days=product.delivery_days,
                    created_at=created_at,
                )
            else:
                transaction.status = TransactionStatus.FAILED
            transaction.payments = attempts

        transaction.events = [
            AgentEvent(
                agent=AgentName.BUYER_AGENT,
                event="REQUEST_UNDERSTOOD",
                summary="Parsed the customer request into structured requirements.",
                status=EventStatus.SUCCESS,
                latency_ms=rng.randint(180, 900),
                created_at=created_at,
            ),
            AgentEvent(
                agent=AgentName.RISK_AGENT,
                event="RISK_ASSESSED",
                summary=f"Risk {level.value} at score {score}.",
                status=EventStatus.SUCCESS,
                latency_ms=rng.randint(20, 120),
                created_at=created_at,
            ),
            AgentEvent(
                agent=AgentName.PAYMENT_AGENT,
                event="PAYMENT_COMPLETED"
                if transaction.status is TransactionStatus.COMPLETED
                else "PAYMENT_NOT_EXECUTED",
                summary=f"Transaction ended in state {transaction.status.value}.",
                status=EventStatus.SUCCESS
                if transaction.status is TransactionStatus.COMPLETED
                else EventStatus.BLOCKED,
                latency_ms=rng.randint(300, 2_400),
                created_at=created_at,
            ),
        ]

        batch.append(transaction)

        if len(batch) >= 500:
            session.add_all(batch)
            session.commit()
            batch = []

    if batch:
        session.add_all(batch)
        session.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Razoriel with synthetic data.")
    parser.add_argument("--scale", choices=sorted(SCALES), default="full")
    parser.add_argument("--reset", action="store_true", help="Delete existing data first.")
    args = parser.parse_args()

    scale = SCALES[args.scale]
    rng = random.Random(RANDOM_SEED)

    with SessionLocal() as session:
        if args.reset:
            _reset(session)
        seed_policies(session)
        merchants = seed_merchants(session, rng, scale.merchants)
        products = seed_products(session, rng, merchants, scale.products)
        customers = seed_customers(session, rng, scale.customers)
        seed_transactions(session, rng, customers, products, scale.transactions)

    print(
        f"Seeded SYNTHETIC data: {len(merchants)} merchants, {len(products)} products, "
        f"{len(customers)} customers, {scale.transactions} transactions."
    )


if __name__ == "__main__":
    main()
