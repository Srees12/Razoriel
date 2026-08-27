"""Money helpers.

All monetary amounts are stored and moved around as integer paise so that no
rounding error can ever be introduced. Razorpay's API also expects paise.
"""

from decimal import ROUND_HALF_UP, Decimal

PAISE_PER_RUPEE = 100


def rupees_to_paise(rupees: Decimal | int | str) -> int:
    value = Decimal(str(rupees)) * PAISE_PER_RUPEE
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def paise_to_rupees(paise: int) -> Decimal:
    return (Decimal(paise) / PAISE_PER_RUPEE).quantize(Decimal("0.01"))


def format_inr(paise: int) -> str:
    return f"\u20b9{paise_to_rupees(paise):,.2f}"
