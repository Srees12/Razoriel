import uuid
from typing import Any

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import (
    AgentName,
    EventStatus,
    OrderStatus,
    PaymentProvider,
    PaymentStatus,
    PolicyDecision,
    RiskDecision,
    RiskLevel,
    TransactionStatus,
)


class Transaction(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """The workflow record the orchestrator advances; survives server restarts."""

    __tablename__ = "transactions"

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("customers.id", ondelete="RESTRICT"), nullable=False
    )
    merchant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="RESTRICT"), nullable=True
    )
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("products.id", ondelete="RESTRICT"), nullable=True
    )

    request_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    requirements: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    # Integer paise.
    original_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    negotiated_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    budget_max: Mapped[int | None] = mapped_column(Integer, nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)

    status: Mapped[TransactionStatus] = mapped_column(
        String(32), default=TransactionStatus.CREATED, nullable=False, index=True
    )
    risk_score: Mapped[float | None] = mapped_column(Numeric(4, 3), nullable=True)
    risk_level: Mapped[RiskLevel | None] = mapped_column(String(16), nullable=True)
    policy_decision: Mapped[PolicyDecision | None] = mapped_column(String(40), nullable=True)
    approval_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)

    negotiations: Mapped[list["Negotiation"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )
    risk_assessments: Mapped[list["RiskAssessment"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )
    events: Mapped[list["AgentEvent"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan"
    )
    order: Mapped["Order | None"] = relationship(
        back_populates="transaction", uselist=False, cascade="all, delete-orphan"
    )


class Negotiation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One round of a bounded buyer/merchant negotiation."""

    __tablename__ = "negotiations"
    __table_args__ = (
        UniqueConstraint("transaction_id", "round_number", "agent", name="uq_negotiation_round"),
    )

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False
    )
    round_number: Mapped[int] = mapped_column(Integer, nullable=False)
    agent: Mapped[AgentName] = mapped_column(String(32), nullable=False)
    offer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    counter_offer: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    accepted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    transaction: Mapped[Transaction] = relationship(back_populates="negotiations")


class RiskAssessment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "risk_assessments"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False
    )
    risk_score: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False)
    risk_level: Mapped[RiskLevel] = mapped_column(String(16), nullable=False)
    decision: Mapped[RiskDecision] = mapped_column(String(16), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(JSONB, default=list, nullable=False)
    features: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    transaction: Mapped[Transaction] = relationship(back_populates="risk_assessments")


class Payment(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A single payment attempt. `idempotency_key` prevents duplicate execution."""

    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint("transaction_id", "attempt_number", name="uq_payment_attempt"),
    )

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    status: Mapped[PaymentStatus] = mapped_column(
        String(16), default=PaymentStatus.CREATED, nullable=False
    )
    provider: Mapped[PaymentProvider] = mapped_column(String(24), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    provider_order_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    transaction: Mapped[Transaction] = relationship(back_populates="payments")


class Order(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "orders"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("transactions.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.id", ondelete="SET NULL"), nullable=True
    )
    order_number: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[OrderStatus] = mapped_column(
        String(16), default=OrderStatus.CONFIRMED, nullable=False
    )
    expected_delivery_days: Mapped[int] = mapped_column(Integer, default=4, nullable=False)

    transaction: Mapped[Transaction] = relationship(back_populates="order")


class AgentEvent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Audit trail entry. Stores decision summaries only, never chain-of-thought."""

    __tablename__ = "agent_events"

    transaction_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("transactions.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    agent: Mapped[AgentName] = mapped_column(String(32), nullable=False)
    event: Mapped[str] = mapped_column(String(80), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[EventStatus] = mapped_column(
        String(16), default=EventStatus.SUCCESS, nullable=False
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    transaction: Mapped[Transaction] = relationship(back_populates="events")


class Policy(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Configurable policy values; the policy engine reads these, never constants."""

    __tablename__ = "policies"

    key: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
