"""Reorder decisions, the pure part (S-3.4): which variants get "order N", with which
numbers, confidence and explanation. Numbers calculated by hand (phase-3 Task 3.2),
L = lead time, C = cover target (defaults 7 and 14), reorder point = L + 7.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest

from app.alerts.urgent import is_urgent
from app.decisions.found import allowed_numbers, facts
from app.llm.explain import explain
from app.llm.fake import DraftLLM
from app.reorder.decisions import (
    confidence_of,
    prompt_of,
    recent_rate,
    reorder_decisions,
    season_inputs,
    season_with_learned,
)
from app.reorder.load import ReorderData, VariantStock
from app.seasons.learn import LearnedSeason
from app.seasons.load import SeasonTag
from app.settings.store_settings import StoreSettings

TODAY = date(2027, 1, 10)
CONFIRMED_ALL_YEAR = SeasonTag("all_year", True)
PRODUCT = uuid4()


def flat_history(days=56, pattern=(3, 4)):
    """`days` usable days alternating 3 and 4 (3.5 a day): trend flat."""
    units = tuple(pattern[n % len(pattern)] for n in range(days))
    return units, (True,) * days


def variant(stock, rate, history=None, product=PRODUCT):
    units, usable = history if history is not None else flat_history()
    return VariantStock(
        variant_id=uuid4(),
        product_id=product,
        stock=stock,
        daily_rate=None if rate is None else Decimal(rate),
        units=units,
        usable=usable,
    )


def data(*variants, today=TODAY, seasons=None, lead_times=None, settings=None, learned=None):
    return ReorderData(
        today=today,
        settings=settings or StoreSettings(),
        lead_times=lead_times or {},
        # Confirmed all_year unless the test says otherwise: an untagged or only suggested
        # product is its own case (season_unknown, low, short cover). A plain string is
        # a season the owner confirmed; pass a SeasonTag for a suggestion.
        seasons={v.product_id: CONFIRMED_ALL_YEAR for v in variants}
        if seasons is None
        else {k: t if isinstance(t, SeasonTag) else SeasonTag(t, True) for k, t in seasons.items()},
        variants=list(variants),
        learned=learned or {},
    )


def values(decision):
    return {n.name: n.value for n in decision.numbers}


def test_an_ordinary_reorder_with_its_numbers():
    # stock 14, rate 3.5 -> cover 4 < 14 -> order ceil(3.5 × 21 − 14) = ceil(59.5) = 60
    v = variant(14, "3.5")
    (d,) = reorder_decisions(data(v))
    assert (d.type, d.product_id, d.variant_id, d.reason, d.cap) == (
        "reorder",
        PRODUCT,
        v.variant_id,
        "reorder",
        None,
    )
    assert [(n.name, n.value, n.unit) for n in d.numbers] == [
        ("units_in_stock", "14", "units"),
        ("daily_forecast", "3.50", "units"),
        ("days_of_cover", "4.0", "days"),
        ("supplier_lead_time", "7", "days"),
        ("cover_target", "14", "days"),
        ("order_quantity", "60", "units"),
    ]
    assert d.confidence == "high"  # 56 usable days, flat trend
    assert d.related_product_id is None


def test_enough_stock_or_an_unknown_rate_means_no_decision():
    # stock 100 at 3.5 -> cover 28.57 >= 14
    assert reorder_decisions(data(variant(100, "3.5"))) == []
    # rate 0 (every day out of stock, or no sale): unknown, never "infinite cover"
    assert reorder_decisions(data(variant(0, "0"))) == []
    assert reorder_decisions(data(variant(0, None))) == []  # no forecast at all


def test_the_products_own_lead_time_wins_over_the_default():
    # L 3 -> reorder point 10 > cover 4 -> ceil(3.5 × 17 − 14) = ceil(45.5) = 46
    (d,) = reorder_decisions(data(variant(14, "3.5"), lead_times={PRODUCT: 3}))
    assert (values(d)["supplier_lead_time"], values(d)["order_quantity"]) == ("3", "46")


def test_the_cover_target_comes_from_the_settings():
    # C 21 -> ceil(3.5 × 28 − 14) = 84
    (d,) = reorder_decisions(data(variant(14, "3.5"), settings=StoreSettings(cover_target_days=21)))
    assert (values(d)["cover_target"], values(d)["order_quantity"]) == ("21", "84")


# ---- seasons ---------------------------------------------------------------------


def test_no_season_row_means_low_confidence_season_unknown_and_a_short_cover():
    """Phase-3 review C-1: umbrellas on 25 March whose tag is missing (the LLM failed):
    the guard cannot check, so the decision is low confidence, says the season is
    unknown, and orders only a short cover: ceil(5.72 × (7 + 7)) = ceil(80.08) = 81
    instead of ceil(5.72 × 21) = 121. Nothing in it claims a season."""
    assert season_inputs(None, TODAY) == (None, True)
    (d,) = reorder_decisions(data(variant(0, "5.72"), today=date(2027, 3, 25), seasons={}))
    assert (d.reason, d.cap) == ("reorder_capped", "season_unconfirmed")
    assert (d.season_unknown, d.confidence) == (True, "low")
    assert values(d)["order_quantity"] == "81" and values(d)["short_cover_days"] == "14"
    assert "days_to_season_end" not in values(d)
    assert facts(d)["season_unknown"] is True
    # Confirmed all_year: known, high, the full 121.
    (tagged,) = reorder_decisions(data(variant(0, "5.72"), today=date(2027, 3, 25)))
    assert (tagged.season_unknown, tagged.confidence, tagged.reason) == (False, "high", "reorder")
    assert values(tagged)["order_quantity"] == "121"
    assert "season_unknown" not in facts(tagged)


def test_rain_boots_the_llm_called_all_year_are_not_trusted():
    """Phase-3 review C-1, the review's example: "Rain boots", the LLM suggested all_year
    (not confirmed), 2027-03-20, rate 5.52, stock 0, lead 7 -> ceil(5.52 × 14) = 78
    (not 116), low, season_unknown. Confirmed all_year -> 116, not capped."""
    v = variant(0, "5.52")
    suggested = {PRODUCT: SeasonTag("all_year", False)}
    (d,) = reorder_decisions(data(v, today=date(2027, 3, 20), seasons=suggested))
    assert values(d)["order_quantity"] == "78"
    assert (d.confidence, d.season_unknown, d.cap) == ("low", True, "season_unconfirmed")
    (confirmed,) = reorder_decisions(data(v, today=date(2027, 3, 20)))
    assert values(confirmed)["order_quantity"] == "116" and confirmed.cap is None


def test_a_suggested_seasonal_tag_still_applies_the_guard():
    # Suggested winter on 2027-03-25: the delivery arrives after winter -> no order, as
    # for a confirmed tag (a suggestion may only make the order smaller or stop it).
    suggested = {PRODUCT: SeasonTag("winter", False)}
    assert (
        reorder_decisions(data(variant(0, "5.72"), today=date(2027, 3, 25), seasons=suggested))
        == []
    )
    # 12 days left: the season cap 20 is smaller than the short cover -> 20, low, unknown.
    v = variant(10, "4", history=flat_history(pattern=(4,)))
    (d,) = reorder_decisions(
        data(v, today=date(2027, 3, 20), seasons={PRODUCT: SeasonTag("winter", False)})
    )
    assert (values(d)["order_quantity"], d.cap) == ("20", "season_ending")
    assert (d.confidence, d.season_unknown) == ("low", True)


def test_umbrellas_at_the_end_of_winter_get_no_order():
    """Anti-goal (intent §10): today 2027-03-25, winter ends 03-31, L 7 -> the delivery
    arrives 04-01, after the season -> no decision (unguarded: 121)."""
    d = data(variant(0, "5.72"), today=date(2027, 3, 25), seasons={PRODUCT: "winter"})
    assert reorder_decisions(d) == []
    # The owner corrected the tag to all_year: the guard stops capping -> 121
    d = data(variant(0, "5.72"), today=date(2027, 3, 25), seasons={PRODUCT: "all_year"})
    (decision,) = reorder_decisions(d)
    assert values(decision)["order_quantity"] == "121" and decision.reason == "reorder"


def test_umbrellas_with_12_days_left_are_capped():
    # today 03-20, stock 10, rate 4: arrival 03-27; 03-27..03-31 = 5 days; stock left at
    # arrival max(0, 10 − 28) = 0 -> 20 (unguarded 74). Season ends in 11 days.
    v = variant(10, "4", history=flat_history(pattern=(4,)))
    (d,) = reorder_decisions(data(v, today=date(2027, 3, 20), seasons={PRODUCT: "winter"}))
    assert (d.reason, d.cap) == ("reorder_capped", "season_ending")
    assert values(d)["days_to_season_end"] == "11"
    assert values(d)["order_quantity"] == "20"
    assert d.confidence == "medium"  # capped: at most medium


def test_summer_shirts_at_the_end_of_summer_are_capped_at_39():
    # today 09-20, rate 9.52, stock 0: arrival 09-27, 4 days -> ceil(38.08) = 39 (not 200)
    v = variant(0, "9.52")
    (d,) = reorder_decisions(data(v, today=date(2027, 9, 20), seasons={PRODUCT: "summer"}))
    assert values(d)["order_quantity"] == "39" and d.reason == "reorder_capped"


def test_out_of_season_means_no_order():
    v = variant(0, "5")
    assert reorder_decisions(data(v, today=date(2027, 7, 1), seasons={PRODUCT: "winter"})) == []


# ---- the store's own season (S-5.2, type 5) -----------------------------------------
# Stock 10, rate 4, flat history, L 7, C 14 -> uncapped ceil(4 × 21 − 10) = 74.


def learned(start, end):
    return {PRODUCT: LearnedSeason(start, end, Decimal("1.80"), 14)}


def umbrellas():
    return variant(10, "4", history=flat_history(pattern=(4,)))


def test_the_stores_own_dec_to_feb_season_does_not_stop_a_march_order():
    """Confirmed winter umbrellas, today 2027-03-05, the store's own season Dec–Feb.
    This test used to say "no order" (the learned months replaced the calendar). The
    controller's final ruling (I-1/I-2): a learned season may only make an order
    SMALLER and never blocks by itself; outside its months the calendar applies.
    Winter to 03-31: arrival 03-12, the season does not end before 03-26 (today + L + C)
    -> 74, not capped, as without the learned season."""
    march = date(2027, 3, 5)
    (calendar,) = reorder_decisions(data(umbrellas(), today=march, seasons={PRODUCT: "winter"}))
    assert (values(calendar)["order_quantity"], calendar.cap) == ("74", None)
    own = data(umbrellas(), today=march, seasons={PRODUCT: "winter"}, learned=learned(12, 2))
    (d,) = reorder_decisions(own)
    assert (values(d)["order_quantity"], d.cap) == ("74", None)


def test_after_the_learned_months_the_calendar_end_applies():
    """Learned Dec–Feb, 2027-03-10: not inside the learned months -> the calendar's
    winter, end 03-31. Arrival 03-17; today + 21 = 03-31 is not after the end -> 74."""
    own = data(
        umbrellas(), today=date(2027, 3, 10), seasons={PRODUCT: "winter"}, learned=learned(12, 2)
    )
    (d,) = reorder_decisions(own)
    assert (values(d)["order_quantity"], d.cap) == ("74", None)
    assert season_with_learned("winter", learned(12, 2)[PRODUCT], date(2027, 3, 10), 7) == (
        date(2027, 3, 31),
        True,
    )


def test_a_learned_season_cannot_extend_the_calendar_end():
    """I-1, the intent's "120 umbrellas at the end of winter": confirmed winter, a wet
    spring makes the learned season Jan–May. 2027-03-25, rate 5.72, stock 0, L 7, C 14:
    the learned end 05-31 is LATER than the calendar's 03-31, so it is not used; the
    04-01 delivery is after 03-31 -> no order (never ceil(5.72 × 21) = 121)."""
    rain = variant(0, "5.72", history=flat_history(pattern=(5, 6)))
    jan_may = {PRODUCT: LearnedSeason(1, 5, Decimal("1.60"), 12)}
    today = date(2027, 3, 25)
    assert reorder_decisions(data(rain, today=today, seasons={PRODUCT: "winter"})) == []
    own = data(rain, today=today, seasons={PRODUCT: "winter"}, learned=jan_may)
    assert reorder_decisions(own) == []
    assert season_with_learned("winter", jan_may[PRODUCT], today, 7) == (date(2027, 3, 31), True)
    # Nov–Apr the same: its 04-30 is after the calendar's 03-31 -> the calendar blocks.
    late = data(umbrellas(), today=today, seasons={PRODUCT: "winter"}, learned=learned(11, 4))
    assert reorder_decisions(late) == []


def test_a_learned_season_ending_earlier_caps_the_order():
    """Confirmed winter, learned Dec–Feb, 2027-02-20: inside the learned months and its
    end 02-28 is earlier than the calendar's 03-31 -> season_end 02-28. Arrival 02-27,
    02-27..02-28 = 2 days × 4 = 8, stock left at arrival max(0, 10 − 28) = 0 -> 8
    (the calendar alone: 74)."""
    today = date(2027, 2, 20)
    (calendar,) = reorder_decisions(data(umbrellas(), today=today, seasons={PRODUCT: "winter"}))
    assert values(calendar)["order_quantity"] == "74"
    own = data(umbrellas(), today=today, seasons={PRODUCT: "winter"}, learned=learned(12, 2))
    (d,) = reorder_decisions(own)
    assert (values(d)["order_quantity"], d.cap, values(d)["days_to_season_end"]) == (
        "8",
        "season_ending",
        "8",
    )
    assert season_with_learned("winter", learned(12, 2)[PRODUCT], today, 7) == (
        date(2027, 2, 28),
        True,
    )


def test_a_learned_end_before_the_delivery_never_blocks_by_itself():
    """Learned Dec–Feb, 2027-02-25: the learned end 02-28 is before the 03-04 delivery.
    Used, it would stop the order alone; it never blocks by itself -> the calendar's
    03-31 applies: 74 (today + 21 = 03-18 is before 03-31: not capped)."""
    today = date(2027, 2, 25)
    own = data(umbrellas(), today=today, seasons={PRODUCT: "winter"}, learned=learned(12, 2))
    (d,) = reorder_decisions(own)
    assert (values(d)["order_quantity"], d.cap) == ("74", None)


def test_outside_the_calendar_season_the_learned_season_changes_nothing():
    """Confirmed winter heater, learned Dec–Jan, 2027-11-20 (I-2): the calendar's winter
    is on, so it orders as the calendar says (74) even though November is not in the
    learned months; in July both say out of season."""
    own = data(
        umbrellas(), today=date(2027, 11, 20), seasons={PRODUCT: "winter"}, learned=learned(12, 1)
    )
    (d,) = reorder_decisions(own)
    assert values(d)["order_quantity"] == "74"
    july = data(
        umbrellas(), today=date(2027, 7, 1), seasons={PRODUCT: "winter"}, learned=learned(6, 8)
    )
    assert reorder_decisions(july) == []


def test_a_learned_season_never_turns_an_unconfirmed_product_into_a_known_one():
    """Only suggested winter, store season Dec–Feb, 2027-03-05: the learned season is
    NOT used (the owner did not confirm the product's season): the calendar's winter
    with the short cover, ceil(4 × 14 − 10) = 46 < 74 -> 46, low, season unknown."""
    own = data(
        umbrellas(),
        today=date(2027, 3, 5),
        seasons={PRODUCT: SeasonTag("winter", False)},
        learned=learned(12, 2),
    )
    (d,) = reorder_decisions(own)
    assert (values(d)["order_quantity"], d.cap) == ("46", "season_unconfirmed")
    assert (d.confidence, d.season_unknown) == ("low", True)
    # No tag at all: the same, no season (the learned row does not give one).
    (d,) = reorder_decisions(
        data(umbrellas(), today=date(2027, 3, 5), seasons={}, learned=learned(12, 2))
    )
    assert (values(d)["order_quantity"], d.season_unknown) == ("46", True)


def test_a_confirmed_all_year_product_ignores_its_learned_season():
    """Controller's ruling (fix round 1): a confirmed all_year means the owner says it
    sells all year; the learned Dec–Jan is shown on the Seasons screen only. June,
    stock 10, rate 4 -> the ordinary 74, not blocked; March the same."""
    for today in (date(2027, 6, 10), date(2027, 3, 5)):
        (d,) = reorder_decisions(data(umbrellas(), today=today, learned=learned(12, 1)))
        assert (values(d)["order_quantity"], d.reason) == ("74", "reorder")


def test_a_single_month_learned_season_is_not_used_by_the_guard():
    """Confirmed winter, learned Dec only (one month: lumpy orders, not a season):
    the calendar's winter is used. 2027-03-05: winter to 03-31 -> 74 (a learned Dec
    would have blocked it); 2027-03-25: the calendar blocks (delivery 04-01)."""
    one = {PRODUCT: LearnedSeason(12, 12, Decimal("2.10"), 14)}
    (d,) = reorder_decisions(
        data(umbrellas(), today=date(2027, 3, 5), seasons={PRODUCT: "winter"}, learned=one)
    )
    assert (values(d)["order_quantity"], d.cap) == ("74", None)
    late = data(umbrellas(), today=date(2027, 3, 25), seasons={PRODUCT: "winter"}, learned=one)
    assert reorder_decisions(late) == []


# ---- falling trend -----------------------------------------------------------------


def test_a_falling_trend_plans_with_the_recent_rate():
    # previous 28 days 4/day, recent 28 days 2/day -> falling; last 7 days 2/day.
    # stock 10, rate used 2 -> cover 5 -> ceil(2 × 21 − 10) = 32 (unguarded ceil(84 − 10) = 74)
    history = ((4,) * 28 + (2,) * 28, (True,) * 56)
    (d,) = reorder_decisions(data(variant(10, "4", history=history)))
    assert (d.reason, d.cap) == ("reorder_capped", "falling")
    assert [(n.name, n.value) for n in d.numbers] == [
        ("units_in_stock", "10"),
        ("daily_forecast", "4.00"),
        ("recent_daily_rate", "2.00"),
        ("days_of_cover", "5.0"),
        ("supplier_lead_time", "7"),
        ("cover_target", "14"),
        ("order_quantity", "32"),
    ]
    assert d.confidence == "medium"  # would be high, but capped


def test_recent_rate_uses_usable_days_only():
    # 8 days; the last 7 are 9, 0, 0, 0, 0, 2, 4 and only 9, 2, 4 were usable
    # (the zeros were stock-out days) -> 15 / 3 = 5. The first day (20) is too old.
    units = (20, 9, 0, 0, 0, 0, 2, 4)
    usable = (True, True, False, False, False, False, True, True)
    assert recent_rate(variant(0, "1", history=(units, usable))) == Decimal(5)
    none_usable = variant(0, "1", history=((0,) * 7, (False,) * 7))
    assert recent_rate(none_usable) is None


# ---- other cases -------------------------------------------------------------------


def test_negative_stock_is_owed_and_ordered_too():
    # stock −5, rate 4: cover −1.25 -> shown −1.3; ceil(4 × 21 + 5) = 89
    (d,) = reorder_decisions(data(variant(-5, "4")))
    assert values(d)["units_in_stock"] == "-5"
    assert values(d)["days_of_cover"] == "-1.3"
    assert values(d)["order_quantity"] == "89"


def test_each_variant_is_its_own_decision():
    small, large = variant(14, "3.5"), variant(100, "3.5")
    other = variant(0, "2", product=uuid4())
    found = reorder_decisions(data(small, large, other))
    assert [(d.product_id, d.variant_id) for d in found] == [
        (PRODUCT, small.variant_id),
        (other.product_id, other.variant_id),
    ]


def test_a_recent_rate_that_rounds_to_the_forecast_is_not_a_fall():
    # Trend falling (4/day then 2/day), last 7 days 2.00 a day, forecast 2.004: both
    # show as "2.00", so no "falling" card: uncapped ceil(2.004 × 21 − 10) = ceil(32.084) = 33
    history = ((4,) * 28 + (2,) * 28, (True,) * 56)
    (d,) = reorder_decisions(data(variant(10, "2.004", history=history)))
    assert (d.reason, d.cap) == ("reorder", None)
    assert "recent_daily_rate" not in values(d) and values(d)["order_quantity"] == "33"


@pytest.mark.parametrize(
    "stock, rate, shown, urgent",
    [
        # 28 / 4.023 = 6.9600... -> rounded DOWN "6.9" < lead 7: urgent (HALF_UP said 7.0)
        (28, "4.023", "6.9", True),
        (28, "4", "7.0", False),  # exactly 7 days: not under the lead time
        (27, "4", "6.7", True),  # 6.75
    ],
)
def test_shown_days_of_cover_keep_the_urgent_rule_exact(stock, rate, shown, urgent):
    """The alert rule (app/alerts/urgent.py) compares the stored strings; cover is rounded
    down, so "shown < lead time" is the same as "exact < lead time"."""
    (d,) = reorder_decisions(data(variant(stock, rate)))
    assert values(d)["days_of_cover"] == shown
    assert is_urgent(values(d)) is urgent


@pytest.mark.anyio
@pytest.mark.parametrize(
    "stock, start",
    [(-5, "כבר נמכרו 5 יחידות שאין במלאי"), (0, "המוצר אזל מהמלאי.")],
)
async def test_sold_out_or_oversold_has_its_own_sentence(stock, start):
    (d,) = reorder_decisions(data(variant(stock, "4")))
    text = await explain(DraftLLM(), prompt_of(d), allowed_numbers(d))
    assert text.startswith(start) and "יספיק" not in text and "-1.3" not in text


@pytest.mark.anyio
async def test_the_season_unknown_explanation_says_so_without_a_number():
    (d,) = reorder_decisions(data(variant(14, "3.5"), seasons={}))
    assert "season_unknown" in prompt_of(d)
    text = await explain(DraftLLM(), prompt_of(d), allowed_numbers(d))
    # short cover: ceil(3.5 × 14 − 14) = 35 for 14 days, instead of 60 for 21
    assert text.startswith("עונת המוצר עוד לא אושרה")
    assert "רק 35 יחידות" in text and "ל-14 ימים" in text


@pytest.mark.parametrize(
    "usable_days, trend, capped, level",
    [
        (56, "flat", False, "high"),
        (56, "unknown", False, "medium"),
        (56, "rising", True, "medium"),
        (28, "flat", False, "medium"),
        (27, "flat", False, "low"),
        (10, "unknown", True, "low"),
    ],
)
def test_confidence(usable_days, trend, capped, level):
    assert confidence_of(usable_days, trend, capped) == level


def test_a_short_history_is_low_confidence():
    (d,) = reorder_decisions(data(variant(0, "3", history=flat_history(days=10))))
    assert d.confidence == "low"


# ---- the explanation (draft LLM, number check on) ----------------------------------


@pytest.mark.anyio
async def test_the_explanations_pass_the_number_check_and_claim_no_season():
    plain_one = reorder_decisions(data(variant(14, "3.5")))[0]
    text = await explain(DraftLLM(), prompt_of(plain_one), allowed_numbers(plain_one))
    assert text == (
        "המלאי של המוצר (14 יחידות) יספיק לכ-4.0 ימים לפי תחזית של 3.50 יחידות ביום,"
        " וזמן האספקה הוא 7 ימים. מומלץ להזמין 60 יחידות, כדי שיהיה מלאי ל-14 ימים"
        " אחרי שההזמנה תגיע. ההחלטה שלך."
    )
    assert "עונה" not in text  # no season claimed

    v = variant(10, "4", history=flat_history(pattern=(4,)))
    capped = reorder_decisions(data(v, today=date(2027, 3, 20), seasons={PRODUCT: "winter"}))[0]
    text = await explain(DraftLLM(), prompt_of(capped), allowed_numbers(capped))
    assert "העונה של המוצר נגמרת בעוד 11 ימים" in text and "רק 20 יחידות" in text

    history = ((4,) * 28 + (2,) * 28, (True,) * 56)
    falling = reorder_decisions(data(variant(10, "4", history=history)))[0]
    text = await explain(DraftLLM(), prompt_of(falling), allowed_numbers(falling))
    assert "יורדות" in text and "2.00" in text and "רק 32 יחידות" in text
    assert "עונה" not in text


def test_the_prompt_has_the_numbers_and_no_product_id():
    d = reorder_decisions(data(variant(14, "3.5")))[0]
    prompt = prompt_of(d)
    assert '"order_quantity"' in prompt and '"60"' in prompt
    assert str(PRODUCT) not in prompt and str(d.variant_id) not in prompt
