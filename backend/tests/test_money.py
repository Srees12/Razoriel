from decimal import Decimal

from app.core.money import format_inr, paise_to_rupees, rupees_to_paise


def test_rupees_to_paise_is_exact_for_decimal_input():
    assert rupees_to_paise(Decimal("4800.00")) == 480_000
    assert rupees_to_paise("4550.55") == 455_055
    assert rupees_to_paise(1) == 100


def test_paise_to_rupees_round_trips():
    assert paise_to_rupees(455_055) == Decimal("4550.55")
    assert rupees_to_paise(paise_to_rupees(480_000)) == 480_000


def test_format_inr_renders_grouped_rupees():
    assert format_inr(480_000) == "\u20b94,800.00"
