"""Discount for dead stock (M-3.2): the lowest price that still makes sense.

Pure code, no database. Hand numbers from docs/prototype/plans/phase-3.md, Task 3.3.
Margin is profit / revenue without VAT, like the profit screen (app/profit/summary.py):
  floor     = ceil to a whole shekel of cost / (1 − m) × (1 + VAT)
  new price = max(floor, round UP to a shekel of price × (1 − max discount))
  None when the new price is less than 5% below today's price.
Review round 1 replaced the plan's "round DOWN": never more off than the owner allows.
"""

from decimal import Decimal as D

import pytest

from app.deadstock.discount import (
    MIN_USEFUL_DISCOUNT,
    DiscountSuggestion,
    price_floor,
    suggest_discount,
)

VAT = D("0.18")
M = D("0.15")


def test_floor_cost_60():
    # 60 / 0.85 = 70.588… × 1.18 = 83.294… -> rounded UP to 84.
    assert price_floor(D("60"), VAT, M) == D("84.00")


def test_floor_never_rounds_below_an_exact_shekel():
    # 85 / 0.85 = 100 × 1.18 = 118 exactly -> 118, not 119.
    assert price_floor(D("85"), VAT, M) == D("118.00")


def test_floor_with_no_minimum_margin_is_cost_plus_vat():
    # 60 × 1.18 = 70.8 -> 71.
    assert price_floor(D("60"), VAT, D("0")) == D("71.00")


def test_discount_stops_at_the_floor():
    # 117 × 0.7 = 81.9 -> 82 < floor 84 -> 84. (117 − 84) / 117 = 28.2% off.
    # At 84: 84 / 1.18 = 71.186… − 60 = 11.19 profit; 11.186 / 71.186 = 15.7% ≥ 15%.
    s = suggest_discount(D("117"), D("60"), VAT, M, D("0.30"))
    assert s == DiscountSuggestion(
        new_price=D("84.00"),
        floor=D("84.00"),
        discount_percent=D("28.2"),
        profit_per_unit_after=D("11.19"),
        margin_after=D("15.7"),
    )


def test_discount_above_the_floor_uses_the_max_discount():
    # price 200, cost 60, max 0.30: 200 × 0.7 = 140 ≥ 84 -> 140, 30.0% off.
    # 140 / 1.18 = 118.644… − 60 = 58.64; 58.644 / 118.644 = 49.4%.
    s = suggest_discount(D("200"), D("60"), VAT, M, D("0.30"))
    assert s is not None
    assert s.new_price == D("140.00")
    assert s.discount_percent == D("30.0")
    assert s.profit_per_unit_after == D("58.64")
    assert s.margin_after == D("49.4")


def test_no_discount_when_the_floor_is_at_or_above_the_price():
    # cost 85: floor 85 / 0.85 = 100 × 1.18 = 118 ≥ 117 -> no discount makes sense.
    assert suggest_discount(D("117"), D("85"), VAT, M, D("0.30")) is None


def test_never_more_off_than_the_max_discount():
    # cost 40: floor 40 / 0.85 × 1.18 = 55.53 -> 56. 117 × 0.7 = 81.9 -> UP to 82
    # (35 / 117 = 29.9% off ≤ 30%), not 81 (30.8%). 82 / 1.18 = 69.49 − 40 = 29.49;
    # 29.49 / 69.49 = 42.4%.
    s = suggest_discount(D("117"), D("40"), VAT, M, D("0.30"))
    assert s is not None
    assert s.new_price == D("82.00")
    assert s.discount_percent == D("29.9")
    assert s.profit_per_unit_after == D("29.49")
    assert s.margin_after == D("42.4")


def test_no_discount_allowed_means_no_suggestion():
    assert suggest_discount(D("117.50"), D("40"), VAT, M, D("0")) is None


def test_a_discount_under_5_percent_is_not_suggested():
    # price 84.50, cost 60 -> floor 84: 0.50 / 84.50 = 0.6% off < 5% -> None.
    assert MIN_USEFUL_DISCOUNT == D("0.05")
    assert suggest_discount(D("84.50"), D("60"), VAT, M, D("0.30")) is None


def test_discount_of_exactly_5_percent_is_suggested():
    # price 100, cost 60 (floor 84), max 0.05: 100 × 0.95 = 95 -> exactly 5% off.
    s = suggest_discount(D("100"), D("60"), VAT, M, D("0.05"))
    assert s is not None and s.new_price == D("95.00") and s.discount_percent == D("5.0")


def test_no_discount_when_the_price_is_exactly_the_floor():
    assert suggest_discount(D("84"), D("60"), VAT, M, D("0.30")) is None


@pytest.mark.parametrize(
    "price, cost, vat, m, max_discount",
    [
        ("117", "-1", "0.18", "0.15", "0.30"),  # negative cost
        ("0", "60", "0.18", "0.15", "0.30"),  # free price
        ("-5", "60", "0.18", "0.15", "0.30"),
        ("117", "60", "0.18", "-0.01", "0.30"),  # margin below 0
        ("117", "60", "0.18", "0.91", "0.30"),  # margin above 90%
        ("117", "60", "-0.01", "0.15", "0.30"),  # VAT below 0
        ("117", "60", "1", "0.15", "0.30"),  # VAT of 100%
        ("117", "60", "0.18", "0.15", "-0.1"),  # negative discount
        ("117", "60", "0.18", "0.15", "1"),  # 100% discount
    ],
)
def test_inputs_that_make_no_sense_are_rejected(price, cost, vat, m, max_discount):
    with pytest.raises(ValueError):
        suggest_discount(D(price), D(cost), D(vat), D(m), D(max_discount))


def test_floor_rejects_bad_inputs():
    with pytest.raises(ValueError):
        price_floor(D("-1"), VAT, M)
    with pytest.raises(ValueError):
        price_floor(D("60"), VAT, D("0.95"))
