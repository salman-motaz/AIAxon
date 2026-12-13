"""VAT is a dated setting, never a constant (intent §3). Numbers calculated by hand."""

from datetime import date
from decimal import Decimal

import pytest

from app.money.vat import VatRate, money, rate_on, vat_inside, without_vat

ISRAEL = [
    VatRate(valid_from=date(2015, 10, 1), rate=Decimal("0.17")),
    VatRate(valid_from=date(2025, 1, 1), rate=Decimal("0.18")),
]


def test_rate_changes_on_its_start_date():
    assert rate_on(date(2024, 12, 31), ISRAEL) == Decimal("0.17")
    assert rate_on(date(2025, 1, 1), ISRAEL) == Decimal("0.18")
    assert rate_on(date(2026, 12, 13), ISRAEL) == Decimal("0.18")


def test_order_of_the_list_does_not_matter():
    assert rate_on(date(2025, 6, 1), list(reversed(ISRAEL))) == Decimal("0.18")


def test_a_day_before_any_known_rate_is_an_error_not_a_guess():
    with pytest.raises(LookupError):
        rate_on(date(2010, 1, 1), ISRAEL)


def test_intent_example_117_at_18_percent():
    # Intent §6 type 2: 117₪ incl. 18% VAT -> 117 / 1.18 = 99.15 without VAT.
    assert vat_inside(Decimal("117.00"), Decimal("0.18")) == Decimal("17.85")
    assert without_vat(Decimal("117.00"), Decimal("0.18")) == Decimal("99.15")


def test_the_two_parts_always_add_up_to_the_price():
    for price in ("0.01", "39.90", "149.00", "999.99"):
        gross = Decimal(price)
        rate = Decimal("0.17")
        assert without_vat(gross, rate) + vat_inside(gross, rate) == gross


def test_money_rounds_half_up_to_agorot():
    assert money(Decimal("17.845")) == Decimal("17.85")
    assert money(Decimal("17.844")) == Decimal("17.84")
