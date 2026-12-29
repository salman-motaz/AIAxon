"""scripts/backtest_decisions.py, the pure parts: the three orders per variant, the
metrics, and the report (which must say it is a simulation on public data).

Hand numbers: L = 7, C = 14 (21 days), stock = 7 × rate rounded half up.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from app.forecast.simple import History, average_28
from app.seasons.learn import LearnedSeason
from scripts.backtest_decisions import (
    Metrics,
    OriginResult,
    Outcome,
    calendar_code_for,
    compare,
    outcome,
    rate_28,
    report,
    score,
)

P = uuid4()
NOV_DEC = LearnedSeason(11, 12, Decimal("2.50"), 18)
JUST_DEC = LearnedSeason(12, 12, Decimal("3.00"), 18)  # one month: not usable_for_guard


def flat(rate: int, days: int = 400):
    return [rate] * days, [True] * days


def test_rate_is_the_28_day_average_on_usable_days_only():
    # last 28 days: 26 usable days of 2, two stock-out days of 0 -> 52 / 26 = 2
    units = [2] * 26 + [0, 0]
    usable = [True] * 26 + [False, False]
    assert rate_28(units, usable) == Decimal(2)
    assert float(rate_28(units, usable)) == average_28(History(units, usable), 1)[0]
    # 10 / 3 stays exact: 21 × 3.333… = 69.999… -> ceil 70, not 71 from a float crumb
    assert rate_28([10, 0, 0], [True] * 3) == Decimal(10) / 3


def test_flat_sales_all_three_policies_order_28():
    # rate 2, stock 14; naive ceil(42) − 14 = 28; plan ceil(2 × 21 − 14) = 28
    units, usable = flat(2)
    o = outcome(units, usable, 40, date(2011, 7, 1), P, None)
    assert o == Outcome(14, 40, {"naive": 28, "plan": 28, "plan_calendar": 28, "plan_season": 28})


def test_a_falling_trend_makes_the_plan_smaller_than_naive():
    # 372 days of 4, then 21 days of 2 and 7 days of 1: rate (42 + 7) / 28 = 1.75,
    # previous window 4 -> falling (1.75 <= 2.8); recent 7-day rate 1 < 1.75 -> used.
    # stock round(12.25) = 12; plan 1 × 21 − 12 = 9; naive ceil(36.75) − 12 = 25
    units = [4] * 372 + [2] * 21 + [1] * 7
    o = outcome(units, [True] * 400, 20, date(2011, 7, 1), P, None)
    assert (o.stock, o.orders) == (
        12,
        {"naive": 25, "plan": 9, "plan_calendar": 9, "plan_season": 9},
    )


def test_the_calendar_code_is_the_fixed_season_sharing_the_most_months():
    assert calendar_code_for(NOV_DEC) == "winter"  # Nov–Mar shares Nov, Dec
    assert calendar_code_for(LearnedSeason(6, 8, Decimal("2"), 18)) == "summer"  # 3 > 2
    assert calendar_code_for(LearnedSeason(8, 9, Decimal("2"), 18)) == "summer"  # tie: first
    assert calendar_code_for(LearnedSeason(10, 10, Decimal("2"), 18)) is None  # none shared


def test_a_learned_end_earlier_than_the_calendar_shortens_the_order():
    # learned Nov–Dec -> confirmed winter (ends 2012-03-31). Origin 12-20 is inside the
    # learned months and 12-31 is earlier than 03-31 and after the 12-27 delivery ->
    # season_end 12-31 (season_with_learned, the app's function): 12-27..12-31 = 5 days
    # × 2 = 10, left at arrival max(0, 14 − 2 × 7) = 0 -> 10. The calendar alone: 28.
    units, usable = flat(2)
    o = outcome(units, usable, 12, date(2011, 12, 20), P, NOV_DEC)
    assert o.orders == {"naive": 28, "plan": 28, "plan_calendar": 28, "plan_season": 10}
    assert (o.has_season, o.in_season, o.ends_soon, o.shortened) == (True, True, True, True)


def test_after_the_learned_months_the_calendar_applies():
    # 2012-01-10: winter is on, January is not in Nov–Dec -> the calendar's end, 28.
    units, usable = flat(2)
    o = outcome(units, usable, 30, date(2012, 1, 10), P, NOV_DEC)
    assert o.orders["plan_season"] == o.orders["plan_calendar"] == 28
    assert (o.in_season, o.shortened) == (True, False)


def test_outside_the_calendar_season_the_guard_orders_nothing():
    # 2011-07-01: out of winter -> no order with the calendar, with or without learning.
    units, usable = flat(2)
    o = outcome(units, usable, 30, date(2011, 7, 1), P, NOV_DEC)
    assert o.orders["plan_season"] == o.orders["plan_calendar"] == 0 and o.orders["plan"] == 28
    assert (o.has_season, o.in_season, o.ends_soon, o.shortened) == (True, False, False, False)


def test_a_one_month_season_is_not_used_by_the_guard():
    units, usable = flat(2)
    o = outcome(units, usable, 30, date(2011, 12, 20), P, JUST_DEC)
    assert o.orders["plan_season"] == o.orders["plan_calendar"] == o.orders["plan"] == 28
    assert o.has_season is False


def test_rate_0_is_unknown_no_row():
    assert outcome([0] * 400, [True] * 400, 5, date(2011, 7, 1), P, None) is None


def test_metrics_by_hand():
    # have 14 + 28 = 42 vs 40: not out, not over (42 <= 80), error 2.
    # have 14 + 10 = 24 vs 5: over (24 > 10), error 19. Ran out: 3 + 0 < 7.
    rows = [
        Outcome(14, 40, {"naive": 28, "plan": 28, "plan_calendar": 28, "plan_season": 28}),
        Outcome(14, 5, {"naive": 10, "plan": 10, "plan_calendar": 10, "plan_season": 10}),
        Outcome(3, 7, {"naive": 0, "plan": 0, "plan_calendar": 0, "plan_season": 0}),
    ]
    m = score(rows, "plan")
    assert m == Metrics(rows=3, ran_out=1, overstock=1, abs_error=25, ordered=38, actual=52)
    assert (m.pct(m.ran_out), m.mae) == ("33.3%", "8.33")


def test_the_report_says_simulation_on_public_data_and_the_settings():
    units, usable = flat(2)
    soon = outcome(units, usable, 12, date(2011, 12, 20), P, NOV_DEC)
    plain = outcome(units, usable, 40, date(2011, 12, 20), P, None)
    result = OriginResult(date(2011, 12, 20), [soon, plain], unknown_rate=3, learned=1)
    text = report([result], date(2009, 12, 1), date(2011, 12, 8), 0.1)
    assert "not a real store, no real" in text and "stock history" in text
    assert "it measures the order rule, not owner outcomes" in text
    assert "`USE_MODEL` is False" in text and "Lead time 7 days, cover target 14 days" in text
    assert "| 2011-12-20 | 2012-01-09 | 2 | 3 | 1 | 1 | 1 |" in text
    # season-ending row: plan 14 + 28 = 42 vs 12 (over: 42 > 24) -> guard 14 + 10 = 24
    # (24 > 24 is not over; 24 >= 12 not out) -> overstock 100% -> 0%, ran out 0% -> 0%
    assert (
        "- Season ends within 21 days (calendar + learned vs none) (1 rows):"
        " 10 units ordered instead of 28;"
    ) in text
    assert "overstock 100.0% -> 0.0%" in text and "Here it helps" in text
    # the learned end shortened the calendar's on that row: 10 instead of 28
    assert "Learned end earlier than the calendar's (learned vs calendar alone) (1 rows)" in text
    # I-4: the cancellation look-ahead is said plainly
    assert "cancelled up to 30 days AFTER it is already missing" in text
    assert "likely small but was not measured" in text


def test_less_overstock_with_more_running_out_is_called_a_trade():
    # plan 14 + 28 = 42 vs actual 30: fine. Guard 14 + 0 = 14 < 30: ran out.
    # A second row: plan 42 vs 10 is over (> 20), guard 14 is not -> a trade, not a gain.
    rows = [
        Outcome(
            14, 30, {"naive": 28, "plan": 28, "plan_calendar": 0, "plan_season": 0}, True, False
        ),
        Outcome(
            14, 10, {"naive": 28, "plan": 28, "plan_calendar": 0, "plan_season": 0}, True, False
        ),
    ]
    text = compare("Outside the learned season", rows)
    assert "ran out 0.0% -> 50.0%, overstock 50.0% -> 0.0%" in text
    assert "A trade, not a clear gain" in text
