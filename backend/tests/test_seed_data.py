"""Invariants the seeded catalogue must satisfy for later phases to be safe."""

from sqlalchemy import select

from app.core.money import rupees_to_paise
from app.models import Merchant, Policy, Product, Transaction
from app.models.enums import AgentName
from app.models.transaction import AgentEvent

REQUIRED_POLICY_KEYS = {
    "autonomous_limit",
    "high_value_limit",
    "max_payment_retries",
    "max_negotiation_rounds",
    "risk_thresholds",
}


def test_policies_are_seeded(db_session):
    keys = set(db_session.scalars(select(Policy.key)).all())
    if not keys:
        import pytest

        pytest.skip("Database has not been seeded; run python -m scripts.seed.")
    assert REQUIRED_POLICY_KEYS <= keys


def test_no_product_floor_exceeds_its_list_price(db_session):
    offenders = db_session.scalars(
        select(Product.id).where(Product.min_acceptable_price > Product.list_price)
    ).all()
    assert offenders == []


def test_demo_running_shoe_has_the_scripted_price_band(db_session):
    product = db_session.scalars(
        select(Product).where(Product.name == "Velocity Runner X")
    ).first()
    if product is None:
        import pytest

        pytest.skip("Database has not been seeded; run python -m scripts.seed.")
    assert product.list_price == rupees_to_paise(4_800)
    assert product.min_acceptable_price == rupees_to_paise(4_500)
    assert 8 in product.attributes["sizes"]


def test_seeded_transactions_are_labelled_synthetic(db_session):
    # Anything the seeder writes is flagged. The only unlabelled transactions are ones the
    # orchestrator created live, which are identifiable by their own audit trail.
    unlabelled = db_session.scalars(
        select(Transaction)
        .where(Transaction.is_synthetic.is_(False))
        .where(
            ~Transaction.events.any(AgentEvent.agent == AgentName.ORCHESTRATOR)
        )
        .limit(1)
    ).all()
    assert unlabelled == []


def test_merchants_have_bounded_discount_limits(db_session):
    merchants = db_session.scalars(select(Merchant)).all()
    for merchant in merchants:
        assert 0 < merchant.max_discount_percent <= 50
        assert merchant.auto_accept_discount_percent <= merchant.max_discount_percent
