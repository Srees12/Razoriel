import uuid
from datetime import date
from typing import Any

from sqlalchemy import Boolean, Date, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.base import TimestampMixin, UUIDPrimaryKeyMixin
from app.models.enums import UserRole


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(String(32), default=UserRole.CUSTOMER, nullable=False)

    customer: Mapped["Customer | None"] = relationship(back_populates="user", uselist=False)


class Customer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A buying party plus the behavioural aggregates the risk engine reads."""

    __tablename__ = "customers"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    account_age_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # Behavioural aggregates, maintained by the transaction services (paise).
    average_transaction_amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_transactions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_payment_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    user: Mapped[User] = relationship(back_populates="customer")


class Merchant(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A selling party. Negotiation limits live here and are enforced in code."""

    __tablename__ = "merchants"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_online: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    rating: Mapped[float] = mapped_column(Numeric(2, 1), default=4.0, nullable=False)
    merchant_since: Mapped[date] = mapped_column(Date, nullable=False)
    # Hard negotiation boundaries; the LLM is never trusted to honour these.
    max_discount_percent: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    auto_accept_discount_percent: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    default_delivery_days: Mapped[int] = mapped_column(Integer, default=4, nullable=False)

    products: Mapped[list["Product"]] = relationship(back_populates="merchant")


class Product(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "products"
    __table_args__ = (Index("ix_products_category_price", "category", "list_price"),)

    merchant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("merchants.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    # All prices are integer paise.
    list_price: Mapped[int] = mapped_column(Integer, nullable=False)
    min_acceptable_price: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_quantity: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    delivery_days: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    is_negotiable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    rating: Mapped[float] = mapped_column(Numeric(2, 1), default=4.0, nullable=False)

    merchant: Mapped[Merchant] = relationship(back_populates="products")
