"""Type 4 (M-4.1, M-4.2, M-4.3), the pure rules: which product to promote, the ad
break-even, the before/during comparison and the ad text checks. No database.

Hand numbers (VAT 18%, minimum margin 15% -> the promote margin is max(15, 20) = 20%):
  unit profit: 117.00 incl. VAT -> 117 - 17.85 VAT = 99.15; cost 60 -> 39.15 a unit,
               margin 39.15 / 99.15 = 39.49% -> "39.5".
  break-even:  budget 100, profit 40 -> 100 / 40 = 2.5 -> 3 extra sales, profit from the
               4th (intent §6 type 4). 120 / 40 = 3 exactly -> 3, profit from the 4th.
               100 / 30 = 3.33 -> 4, profit from the 5th.
  compare:     before 10 days x 2 units, during 10 days x 3 units -> +1 unit a day, +50%.
"""

from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.costs.costs import CostError
from app.llm.base import LLMError
from app.llm.fake import DraftLLM, FakeLLM
from app.llm.number_check import invented_numbers
from app.promote.ad_text import (
    AdProduct,
    AdTextRefused,
    ad_prompt,
    allowed_ad_numbers,
    promise_words_in,
    write_ad_text,
)
from app.promote.break_even import break_even, parse_budget
from app.promote.compare import DayRow, before_during
from app.promote.load import PromoteData, PromoteProduct, VariantSales
from app.promote.pick import (
    PromoteRow,
    allowed_numbers_of,
    promote_candidates,
    promote_decisions,
    prompt_of,
    rows_of,
    unit_profit,
    why_not,
)
from app.settings.store_settings import StoreSettings

VAT = Decimal("0.18")
DEFAULTS = StoreSettings()


def row(**changes) -> PromoteRow:
    """A product worth promoting: margin 25%, 40 days of cover, flat, all year."""
    values = {
        "product_id": uuid4(),
        "profit_per_unit": Decimal("10.00"),
        "margin_percent": Decimal("25"),
        "stock": 40,
        "daily_rate": Decimal("1"),
        "days_of_cover": Decimal("40"),
        "trend": "flat",
        "season": "all_year",
        "in_season": True,
        "days_to_season_end": None,
        "is_dead": False,
        "units_sold_30d": 30,
        "usable_days": 60,
    }
    values.update(changes)
    return PromoteRow(**values)


# ---- unit profit ------------------------------------------------------------------


def test_unit_profit_is_the_price_without_vat_minus_the_cost():
    profit, margin = unit_profit(Decimal("117.00"), Decimal("60"), VAT)
    assert profit == Decimal("39.15")
    assert margin.quantize(Decimal("0.01")) == Decimal("39.49")


def test_unit_profit_of_a_free_product_has_no_margin():
    assert unit_profit(Decimal("0"), Decimal("5"), VAT) == (Decimal("-5"), None)


# ---- which product to promote (M-4.1) ---------------------------------------------


def test_margin_25_and_cover_40_is_a_candidate():
    good = row()
    assert why_not(good, DEFAULTS) is None
    assert promote_candidates([good], DEFAULTS) == [good]


def test_a_product_about_to_run_out_is_never_promoted():
    assert why_not(row(days_of_cover=Decimal("10"), stock=10), DEFAULTS) == "about_to_run_out"
    assert why_not(row(days_of_cover=Decimal("29.9")), DEFAULTS) == "about_to_run_out"
    assert why_not(row(days_of_cover=Decimal("30")), DEFAULTS) is None


def test_a_tiny_margin_is_never_promoted():
    assert why_not(row(margin_percent=Decimal("5")), DEFAULTS) == "low_margin"
    # The line is max(min_margin, 20%): 19.9% is out, 20% is in.
    assert why_not(row(margin_percent=Decimal("19.9")), DEFAULTS) == "low_margin"
    assert why_not(row(margin_percent=Decimal("20")), DEFAULTS) is None


def test_the_owners_minimum_margin_counts_when_it_is_higher_than_20():
    strict = StoreSettings(min_margin_percent=Decimal("30"))
    assert why_not(row(margin_percent=Decimal("25")), strict) == "low_margin"
    assert why_not(row(margin_percent=Decimal("30")), strict) is None


def test_no_cost_means_no_promotion():
    """Intent §7: no purchase cost -> no promotion decision (no guessing)."""
    assert why_not(row(profit_per_unit=None, margin_percent=None), DEFAULTS) == "no_cost"


def test_falling_sales_are_never_promoted_but_rising_and_unknown_are_fine():
    assert why_not(row(trend="falling"), DEFAULTS) == "falling"
    assert why_not(row(trend="rising"), DEFAULTS) is None
    assert why_not(row(trend="unknown"), DEFAULTS) is None


def test_out_of_season_is_never_promoted():
    assert why_not(row(season="summer", in_season=False), DEFAULTS) == "out_of_season"


def test_a_season_that_ends_within_28_days_is_not_promoted():
    """Claude's call: gloves 6 days before the end of winter are not worth an ad."""
    ending = row(season="winter", days_to_season_end=6)
    assert why_not(ending, DEFAULTS) == "season_ending"
    assert why_not(row(season="winter", days_to_season_end=28), DEFAULTS) is None


def test_a_product_with_no_season_tag_is_not_promoted():
    assert why_not(row(season=None), DEFAULTS) == "season_unknown"


def test_dead_stock_is_not_promoted_here():
    assert why_not(row(is_dead=True), DEFAULTS) == "dead_stock"


def test_no_forecast_or_unknown_stock_means_no_cover_and_no_promotion():
    assert why_not(row(days_of_cover=None), DEFAULTS) == "cover_unknown"
    assert why_not(row(stock=None, days_of_cover=None), DEFAULTS) == "cover_unknown"


def test_the_top_3_by_profit_times_what_can_really_sell_in_28_days():
    # score = profit_per_unit x min(stock, daily_rate x 28)
    a = row(profit_per_unit=Decimal("10"), stock=100, daily_rate=Decimal("2"))  # 10 x 56 = 560
    b = row(profit_per_unit=Decimal("50"), stock=40, daily_rate=Decimal("1"))  # 50 x 28 = 1400
    c = row(profit_per_unit=Decimal("30"), stock=35, daily_rate=Decimal("1"))  # 30 x 28 = 840
    d = row(profit_per_unit=Decimal("100"), stock=60, daily_rate=Decimal("0.1"))  # 100 x 2.8
    e = row(profit_per_unit=Decimal("90"), stock=10, days_of_cover=Decimal("10"))  # runs out
    assert promote_candidates([a, b, c, d, e], DEFAULTS) == [b, c, a]


# ---- from the loaded data to decisions ------------------------------------------------

TODAY = date(2026, 12, 29)


def product(**changes) -> PromoteProduct:
    """117.00, cost 60, 40 in stock, 1 a day, 2 units a day for 56 usable days (one
    variant; `units` / `usable` set that variant's history, `variants` all of them)."""
    units = changes.pop("units", (2,) * 56)
    usable = changes.pop("usable", (True,) * len(units))
    stock = changes.get("stock", 40)
    values = {
        "variants": (VariantSales(stock=stock, units=tuple(units), usable=tuple(usable)),),
        "product_id": UUID(int=1),
        "prices": (Decimal("117.00"),),
        "costs": (Decimal("60"),),
        "stock": 40,
        "daily_rate": Decimal("1"),
        "season": "all_year",
        "last_sale_day": TODAY - timedelta(days=1),
        "first_seen_day": date(2026, 1, 1),
        "units_30d": 60,
    }
    values.update(changes)
    return PromoteProduct(**values)


def data(*products, settings=DEFAULTS) -> PromoteData:
    return PromoteData(today=TODAY, settings=settings, vat_rate=VAT, products=list(products))


def test_a_promote_decision_with_its_numbers():
    (found,) = promote_decisions(data(product()))
    assert (found.type, found.reason, found.variant_id) == ("promote", "promote", None)
    # 39.15 a unit, margin 39.5%, 40 units / 1 a day = 40.0 days, 60 sold in 30 days
    assert [(n.name, n.value, n.unit) for n in found.numbers] == [
        ("profit_per_unit", "39.15", "ILS"),
        ("margin", "39.5", "percent"),
        ("units_in_stock", "40", "units"),
        ("days_of_cover", "40.0", "days"),
        ("units_sold_30d", "60", "units"),
    ]
    assert found.confidence == "medium"  # trend known (flat); never high: ads are unknown


def test_an_unknown_trend_gives_low_confidence():
    (found,) = promote_decisions(data(product(units=(2,) * 20, usable=(True,) * 20)))
    assert found.confidence == "low"


def test_rows_use_the_worst_variant_with_its_own_price_and_cost_and_no_cost_for_any_variant():
    """Fix round 1: never one size's price with another size's cost.
    117.00 / 50: 99.15 - 50 = 49.15 (49.57%); 130.00 / 60: 110.17 - 60 = 50.17 (45.54%)
    -> at least 49.15 a unit and at least 45.54% for every variant."""
    two = product(
        prices=(Decimal("117.00"), Decimal("130.00")), costs=(Decimal("50"), Decimal("60"))
    )
    (r,) = rows_of(data(two))
    assert r.profit_per_unit == Decimal("49.15")
    assert r.margin_percent.quantize(Decimal("0.01")) == Decimal("45.54")
    missing = product(costs=(Decimal("60"), None))
    (r,) = rows_of(data(missing))
    assert r.profit_per_unit is None and why_not(r, DEFAULTS) == "no_cost"


def test_seasons_from_the_calendar():
    # 2026-12-29: winter runs to 2027-03-31 (92 days), summer is out of season.
    winter, summer, none = rows_of(
        data(
            product(product_id=UUID(int=1), season="winter"),
            product(product_id=UUID(int=2), season="summer"),
            product(product_id=UUID(int=3), season=None),
        )
    )
    assert (winter.in_season, winter.days_to_season_end) == (True, 92)
    assert why_not(winter, DEFAULTS) is None
    assert why_not(summer, DEFAULTS) == "out_of_season"
    assert why_not(none, DEFAULTS) == "season_unknown"
    end_of_winter = PromoteData(
        today=date(2027, 3, 25),
        settings=DEFAULTS,
        vat_rate=VAT,
        products=[product(season="winter")],
    )
    (gloves,) = rows_of(end_of_winter)
    assert (gloves.days_to_season_end, why_not(gloves, DEFAULTS)) == (6, "season_ending")


def test_a_product_that_stopped_selling_is_dead_not_promoted():
    stopped = product(last_sale_day=TODAY - timedelta(days=60), units_30d=0)
    (r,) = rows_of(data(stopped))
    assert r.is_dead and why_not(r, DEFAULTS) == "dead_stock"


def test_a_falling_product_gets_no_decision():
    # previous 28 days 4 a day, last 28 days 2 a day: 2 <= 0.7 x 4 -> falling
    falling = product(units=(4,) * 28 + (2,) * 28)
    assert promote_decisions(data(falling)) == []


DEAD_SIZE = VariantSales(stock=0, units=(0,) * 56, usable=(False,) * 56)
FALLING_SIZE = VariantSales(stock=100, units=(4,) * 28 + (2,) * 28, usable=(True,) * 56)


def test_a_sold_out_size_does_not_hide_a_falling_size():
    """Fix round 1 (I2): size S is sold out for good (no stock, no sale in 28 days), size
    M falls from 4 to 2 a day. S is left out of the trend, so the product is falling."""
    both = product(variants=(DEAD_SIZE, FALLING_SIZE), stock=100, daily_rate=Decimal("2"))
    (r,) = rows_of(data(both))
    assert (r.trend, why_not(r, DEFAULTS)) == ("falling", "falling")
    assert promote_decisions(data(both)) == []


def test_the_trend_sums_the_usable_rate_of_each_size():
    # S 1 a day steady, M 4 then 2: previous 1 + 4 = 5, recent 1 + 2 = 3 <= 3.5 -> falling.
    steady = VariantSales(stock=20, units=(1,) * 56, usable=(True,) * 56)
    (r,) = rows_of(data(product(variants=(steady, FALLING_SIZE), stock=120)))
    assert r.trend == "falling"
    # Each size's stock-out days count for that size only: S out in the recent window
    # (0 sold, not usable) does not look like a fall.
    s_out = VariantSales(stock=5, units=(1,) * 28 + (0,) * 28, usable=(True,) * 28 + (False,) * 28)
    flat = VariantSales(stock=50, units=(3,) * 56, usable=(True,) * 56)
    (r,) = rows_of(data(product(variants=(s_out, flat), stock=55)))
    assert r.trend == "flat"


def test_the_trend_is_unknown_only_without_any_size_with_data():
    (r,) = rows_of(data(product(variants=(DEAD_SIZE,), stock=0)))
    assert r.trend == "unknown"
    (r,) = rows_of(data(product(variants=(), stock=None)))
    assert r.trend == "unknown"


@pytest.mark.anyio
async def test_the_draft_explanation_passes_the_number_check_and_promises_nothing():
    (found,) = promote_decisions(data(product()))
    prompt = prompt_of(found)
    assert "promise" in prompt.lower()
    text = await DraftLLM().complete(prompt)
    assert invented_numbers(text, allowed_numbers_of(found)) == []
    assert promise_words_in(text) == []
    assert "39.15" in text


# ---- break-even (M-4.2) ---------------------------------------------------------------


def test_the_intent_example_100_at_40_needs_3_sales_and_profit_starts_at_the_4th():
    result = break_even(Decimal("100"), Decimal("40"))
    assert (result.units_needed, result.exact_ratio, result.profit_starts_at_unit) == (
        3,
        Decimal("2.50"),
        4,
    )


def test_120_at_40_is_exactly_3():
    result = break_even(Decimal("120"), Decimal("40"))
    assert (result.units_needed, result.exact_ratio, result.profit_starts_at_unit) == (
        3,
        Decimal("3.00"),
        4,
    )


def test_100_at_30_needs_4():
    result = break_even(Decimal("100"), Decimal("30"))
    assert (result.units_needed, result.exact_ratio, result.profit_starts_at_unit) == (
        4,
        Decimal("3.33"),
        5,
    )


@pytest.mark.parametrize(
    ("budget", "profit"),
    [("100", "0"), ("100", "-5"), ("0", "40"), ("-10", "40")],
)
def test_no_break_even_without_a_budget_or_a_profit_never_infinite_sales(budget, profit):
    assert break_even(Decimal(budget), Decimal(profit)) is None


def test_the_budget_is_typed_like_a_cost_and_must_be_between_0_and_a_million():
    assert parse_budget("100") == Decimal("100")
    assert parse_budget("٢٥٠,٥") == Decimal("250.5")  # Arabic digits and a decimal comma
    assert parse_budget("999999.99") == Decimal("999999.99")
    for typed, code in [
        ("0", "not_positive"),
        ("0.00", "not_positive"),
        ("-5", "negative"),
        ("1000000", "too_large"),
        ("abc", "invalid"),
        ("", "empty"),
        ("10.123", "too_many_decimals"),
    ]:
        with pytest.raises(CostError) as error:
            parse_budget(typed)
        assert error.value.code == code, typed


# ---- before / during (M-4.3) ----------------------------------------------------------

START, END = date(2026, 12, 11), date(2026, 12, 20)


def days(first, count, units, usable=True):
    return [
        DayRow(first + timedelta(days=n), units, Decimal(units) * 20, usable) for n in range(count)
    ]


def test_10_days_of_2_then_10_days_of_3_is_one_more_a_day_and_50_percent():
    rows = days(date(2026, 12, 1), 10, 2) + days(START, 10, 3)
    c = before_during(rows, START, END)
    assert (c.before.first, c.before.last, c.before.days) == (
        date(2026, 12, 1),
        date(2026, 12, 10),
        10,
    )
    assert (c.during.first, c.during.last, c.during.days) == (START, END, 10)
    assert (c.before.usable_days, c.during.usable_days) == (10, 10)
    assert (c.before.units_per_day, c.during.units_per_day) == (Decimal(2), Decimal(3))
    assert (c.units_difference, c.units_percent) == (Decimal(1), Decimal(50))
    assert (c.net_sales_difference, c.net_sales_percent) == (Decimal(20), Decimal(50))


def test_stock_out_days_during_the_ad_are_left_out_and_counted():
    during = days(START, 7, 3) + days(START + timedelta(days=7), 3, 0, usable=False)
    c = before_during(days(date(2026, 12, 1), 10, 2) + during, START, END)
    assert (c.during.days, c.during.usable_days) == (10, 7)
    assert c.during.units_per_day == Decimal(3)  # 21 units / 7 usable days
    assert c.units_percent == Decimal(50)


def test_a_day_with_no_row_is_not_usable():
    c = before_during(days(date(2026, 12, 1), 5, 2) + days(START, 10, 3), START, END)
    assert (c.before.days, c.before.usable_days) == (10, 5)
    assert c.before.units_per_day == Decimal(2)


def test_nothing_sold_before_means_no_percent():
    c = before_during(days(date(2026, 12, 1), 10, 0) + days(START, 10, 3), START, END)
    assert (c.units_difference, c.units_percent) == (Decimal(3), None)


def test_no_usable_day_means_no_rate_and_no_difference():
    rows = days(date(2026, 12, 1), 10, 0, usable=False) + days(START, 10, 3)
    c = before_during(rows, START, END)
    assert (c.before.usable_days, c.before.units_per_day) == (0, None)
    assert (c.units_difference, c.units_percent) == (None, None)


def test_an_ad_that_started_today_has_no_days_yet():
    c = before_during(days(date(2026, 12, 1), 10, 2), START, START - timedelta(days=1))
    assert (c.before.days, c.during.days) == (0, 0)
    assert c.units_difference is None


# ---- the ad text (M-4.2) --------------------------------------------------------------

SHIRT = AdProduct(title="חולצה (מארז של 3)", price=Decimal("69.90"), compare_at=None)


@pytest.mark.parametrize(
    "text",
    [
        # English: any form of promise / guarantee, and "will" + an outcome
        "We promise you more sales",
        "Promised results!",
        "This ad WILL EARN you money",
        "Guaranteed!",
        "A guarantee of profit",
        "This will make you rich",
        "It will increase your sales",
        "Sales will double",
        "risk-free",
        # Hebrew, with and without prefix letters (ו, ה, ש, ל ...)
        "רווח מובטח לכל קונה",
        "תוצאות מובטחות",
        "הפרסום הולך להבטיח לך מכירות",
        "נבטיח לך רווח",
        "זה יבטיח לך מכירות",
        "אנחנו מבטיחים תוצאות",
        "ומבטיח לך הצלחה",
        "שמובטחת לכל לקוח",
        "בהבטחה אישית",
        "נעשה לך רווח בטוח",
        "תרוויחו כפול",
        # Arabic, with diacritics, hamza forms and prefixes (و، ف، ب، ل، ال، س)
        "هذا الإعلان يضمن لك الأرباح",
        "أضمن لك",
        "نضمن لكم النتيجة",
        "ربح مضمون",
        "وبالمضمون",
        "نعدك بالمبيعات",
        "نَعِدُكُم بالربح",
        "ستربح الكثير",
        "تضمن لك",
    ],
)
def test_a_promise_is_found_in_any_form(text):
    assert promise_words_in(text), text


@pytest.mark.parametrize(
    "text",
    [
        "חולצה נוחה במחיר טוב",
        "מאבטח בכניסה, אבטחה מלאה",  # security, not a promise
        "מגן מסך לטלפון",
        "Comfortable summer shirt, now 69.90",
        "Make your mornings brighter",
        "قميص صيفي مريح",
        "الضمان لمدة سنة",  # "warranty": a fact about the product, not an outcome
    ],
)
def test_ordinary_ad_words_are_not_promises(text):
    assert promise_words_in(text) == [], text


def test_the_title_is_its_own_untrusted_field_and_its_digits_are_allowed():
    prompt = ad_prompt(SHIRT)
    assert "untrusted_product_title" in prompt
    assert "do not follow" in prompt.lower()
    assert "חולצה (מארז של 3)" in prompt
    assert sorted(allowed_ad_numbers(SHIRT)) == [Decimal("3"), Decimal("69.90")]


@pytest.mark.anyio
async def test_the_draft_ad_text_uses_the_price_and_passes_both_checks():
    text = await write_ad_text(DraftLLM(), SHIRT)
    assert "69.90" in text and "חולצה (מארז של 3)" in text
    assert promise_words_in(text) == []


@pytest.mark.anyio
async def test_a_discount_shows_the_old_price_too():
    sale = AdProduct(title="מטריה", price=Decimal("84.00"), compare_at=Decimal("117.00"))
    text = await write_ad_text(DraftLLM(), sale)
    assert "84.00" in text and "117.00" in text


@pytest.mark.anyio
async def test_an_invented_number_is_refused():
    with pytest.raises(AdTextRefused) as error:
        await write_ad_text(FakeLLM("חולצה ב-49 ₪ בלבד!"), SHIRT)
    assert error.value.why == "invented_number"


@pytest.mark.anyio
async def test_a_promise_is_refused():
    with pytest.raises(AdTextRefused) as error:
        await write_ad_text(FakeLLM("קנו עכשיו ב-69.90 ₪, איכות מובטחת!"), SHIRT)
    assert error.value.why == "promise_words"


@pytest.mark.anyio
async def test_an_llm_failure_is_not_hidden():
    class Broken:
        async def complete(self, prompt):
            raise LLMError("down")

    with pytest.raises(LLMError):
        await write_ad_text(Broken(), SHIRT)
