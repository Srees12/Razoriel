"""Reads configurable limits out of the `policies` table.

Limits are data, not constants: an operator changes a row and the engines follow. The
defaults here exist only so a limit is never silently absent when the table has not been
seeded — they are the conservative value, never a permissive one.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.transaction import Policy


def _value(session: Session, key: str) -> dict[str, object] | None:
    policy = session.execute(select(Policy).where(Policy.key == key)).scalar_one_or_none()
    return policy.value if policy else None


def get_count(session: Session, key: str, default: int) -> int:
    value = _value(session, key)
    if value is None:
        return default
    count = value.get("count")
    return int(count) if isinstance(count, int) else default


def get_float(session: Session, key: str, field: str, default: float) -> float:
    value = _value(session, key)
    if value is None:
        return default
    number = value.get(field)
    return float(number) if isinstance(number, int | float) else default


def get_amount(session: Session, key: str, default: int) -> int:
    """Amounts are paise."""
    value = _value(session, key)
    if value is None:
        return default
    amount = value.get("amount")
    return int(amount) if isinstance(amount, int) else default
