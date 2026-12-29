"""Dead-stock decisions, the pure part (M-3.4): a discount, else a bundle, never at a
loss and never for a product without a cost. Settings: the defaults (dead after 60
days, minimum margin 15%, at most 30% off), VAT 18%. Numbers calculated by hand
(phase-3 Task 3.3).
"""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.deadstock.decisions import dead_stock_decisions, prompt_of
from app.deadstock.load import DeadStockData, ProductStock
from app.decisions.found import allowed_numbers
from app.llm.explain import explain
from app.llm.fake import DraftLLM
from app.settings.store_settings import StoreSettings

TODAY = date(2027, 1, 10)
VAT = Decimal("0.18")


def product(
    prices=("117",),
    costs=("60",),
    stock=3,
    days_since_sale=61,
    first_seen_days=400,
    units_30d=0,
    product_type="",
):
    return ProductStock(
        product_id=uuid4(),
        product_type=product_type,
        prices=tuple(Decimal(p) for p in prices),
        costs=tuple(None if c is None else Decimal(c) for c in costs),
        stock=stock,
        last_sale_day=None if days_since_sale is None else TODAY - timedelta(days=days_since_sale),
        first_seen_day=None if first_seen_days is None else TODAY - timedelta(days=first_seen_days),
        units_30d=units_30d,
    )


def charger():
    """A partner that sells: cost 40, price 99, 10 in stock, 12 sold in 30 days."""
    return product(
        prices=("99",),
        costs=("40",),
        stock=10,
        days_since_sale=1,
        units_30d=12,
        product_type="phone",
    )


def data(*products, settings=None):
    return DeadStockData(TODAY, settings or StoreSettings(), VAT, list(products))


def numbers(decision):
    return [(n.name, n.value, n.unit) for n in decision.numbers]


def test_a_dead_product_gets_a_discount_that_keeps_the_margin():
    # floor 60 / 0.85 × 1.18 = 83.29 -> 84; 117 × 0.7 = 81.9 -> 82 < 84 -> 84 (28.2% off)
    shelf = product()
    (d,) = dead_stock_decisions(data(shelf))
    assert (d.type, d.product_id, d.variant_id, d.related_product_id, d.reason) == (
        "dead_stock",
        shelf.product_id,
        None,
        None,
        "discount",
    )
    assert numbers(d) == [
        ("days_without_sale", "61", "days"),
        ("units_in_stock", "3", "units"),
        ("current_price", "117.00", "ILS"),
        ("cost", "60.00", "ILS"),
        ("lowest_sensible_price", "84.00", "ILS"),
        ("suggested_price", "84.00", "ILS"),
        ("discount_percent", "28.2", "percent"),
        ("min_margin", "15", "percent"),
    ]
    assert d.confidence == "medium"  # 61 < 2 × 60


def test_long_dead_is_high_confidence():
    (d,) = dead_stock_decisions(data(product(days_since_sale=120)))
    assert d.confidence == "high"


@pytest.mark.parametrize(
    ("season", "decided"),
    [("summer", False), ("back_to_school", False), ("winter", True), ("all_year", True)],
)
def test_a_seasonal_product_out_of_its_season_is_not_dead(season, decided):
    """2027-01-10: summer and back to school are over, winter is on. Out of season a
    product is quiet by nature (Task 3.7): no discount that goes against the season."""
    shelf = replace(product(days_since_sale=120), season=season)
    assert (len(dead_stock_decisions(data(shelf))) == 1) is decided


@pytest.mark.parametrize("costs", [(None,), ("60", None)])
def test_no_cost_means_no_decision_even_with_a_partner(costs):
    """Intent §7: no purchase cost -> no guessing, no discount and no bundle."""
    shelf = product(prices=("117",) * len(costs), costs=costs)
    assert dead_stock_decisions(data(shelf, charger())) == []


def test_not_dead_or_nothing_on_the_shelf_or_new_means_no_decision():
    assert dead_stock_decisions(data(product(days_since_sale=59))) == []
    assert dead_stock_decisions(data(product(stock=0))) == []
    # never sold, but only known for 10 days: a new product, not dead stock
    assert dead_stock_decisions(data(product(days_since_sale=None, first_seen_days=10))) == []
    # first seen unknown: we can't tell new from old
    assert dead_stock_decisions(data(product(days_since_sale=None, first_seen_days=None))) == []


def test_never_sold_counts_from_the_day_we_first_saw_it():
    (d,) = dead_stock_decisions(data(product(days_since_sale=None, first_seen_days=70)))
    assert numbers(d)[0] == ("days_without_sale", "70", "days")


def test_no_room_for_a_discount_gives_a_bundle_with_a_product_that_sells():
    # case cost 35, price 49: floor 35 / 0.85 × 1.18 = 48.59 -> 49, not below 49 -> no discount.
    # bundle with the charger (cost 40, price 99): floor 75 / 0.85 × 1.18 = 104.12 -> 105;
    # 148 × 0.85 = 125.8 -> 126 -> offer 126 < 148.
    case = product(prices=("49",), costs=("35",), product_type="phone")
    partner = charger()
    (d,) = dead_stock_decisions(data(case, partner))
    assert (d.reason, d.product_id, d.related_product_id) == (
        "bundle",
        case.product_id,
        partner.product_id,
    )
    assert numbers(d) == [
        ("days_without_sale", "61", "days"),
        ("units_in_stock", "3", "units"),
        ("bundle_cost", "75.00", "ILS"),
        ("lowest_sensible_price", "105.00", "ILS"),
        ("bundle_price", "126.00", "ILS"),
        ("separate_price", "148.00", "ILS"),
        ("min_margin", "15", "percent"),
    ]


def test_no_partner_means_no_bundle():
    case = product(prices=("49",), costs=("35",))
    slow = product(prices=("99",), costs=("40",), stock=10, days_since_sale=1, units_30d=4)
    assert dead_stock_decisions(data(case, slow)) == []


def test_variants_with_different_prices_get_no_discount_but_may_get_a_bundle():
    # prices 117 and 129: one discount would not fit both -> no discount.
    # bundle from the lowest price 117 and the highest cost 60:
    # floor (60 + 40) / 0.85 × 1.18 = 138.82 -> 139; (117 + 99) × 0.85 = 183.6 -> 184 < 216.
    mixed = product(prices=("117", "129"), costs=("55", "60"))
    (d,) = dead_stock_decisions(data(mixed, charger()))
    assert d.reason == "bundle"
    values = dict((n, v) for n, v, _ in numbers(d))
    assert (values["bundle_cost"], values["lowest_sensible_price"]) == ("100.00", "139.00")
    assert (values["bundle_price"], values["separate_price"]) == ("184.00", "216.00")
    # Without a partner: nothing (no discount for mixed prices).
    assert dead_stock_decisions(data(mixed)) == []


def test_the_same_price_on_every_variant_is_one_discount_with_the_highest_cost():
    # costs 55 and 60 -> 60 (the floor holds for both): 84, as for one variant
    (d,) = dead_stock_decisions(data(product(prices=("117", "117"), costs=("55", "60"))))
    assert d.reason == "discount"
    assert dict((n, v) for n, v, _ in numbers(d))["suggested_price"] == "84.00"


def test_the_settings_are_used():
    # min margin 20%: floor 60 / 0.8 × 1.18 = 88.5 -> 89; dead after 30 days.
    settings = StoreSettings(min_margin_percent=Decimal("20.00"), dead_stock_days=30)
    (d,) = dead_stock_decisions(data(product(days_since_sale=31), settings=settings))
    values = dict((n, v) for n, v, _ in numbers(d))
    assert (values["suggested_price"], values["min_margin"]) == ("89.00", "20")


@pytest.mark.anyio
async def test_the_explanations_pass_the_number_check():
    (discount,) = dead_stock_decisions(data(product()))
    text = await explain(DraftLLM(), prompt_of(discount), allowed_numbers(discount))
    assert text == (
        "המוצר לא נמכר 61 ימים, ויש ממנו 3 יחידות במלאי. אפשר להוריד את המחיר מ-117.00 ₪"
        " ל-84.00 ₪ (28.2% הנחה), ועדיין להרוויח לפחות 15%. ההחלטה שלך."
    )
    case = product(prices=("49",), costs=("35",), product_type="phone")
    (bundle,) = dead_stock_decisions(data(case, charger()))
    text = await explain(DraftLLM(), prompt_of(bundle), allowed_numbers(bundle))
    assert "126.00 ₪" in text and "148.00 ₪" in text
