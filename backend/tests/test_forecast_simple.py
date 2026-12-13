"""Simple forecasting methods, WAPE and the time split (S-2.2).

These are the yardstick: the model in S-2.3 is only worth using if it beats
them (intent §9.1). So the scoring itself must be right; every number below is
worked out by hand.
"""

from datetime import date

import pytest

from app.forecast.backtest import Score, score_window, wape, window_starts
from app.forecast.simple import History, average_28, last_season


def history(units, usable=None):
    return History(units=units, usable=usable if usable is not None else [True] * len(units))


# ---- WAPE -------------------------------------------------------------------


def test_wape_is_total_error_divided_by_total_sales():
    # errors |10-8| + |0-1| + |5-5| = 3, sales 15 -> 0.2
    assert wape([10, 0, 5], [8, 1, 5]) == pytest.approx(0.2)


def test_wape_without_any_sales_is_not_a_number():
    # Dividing by zero sales would be infinite: the window says nothing.
    assert wape([0, 0], [1, 2]) is None


def test_wape_does_not_let_over_and_under_forecasts_cancel_out():
    # +5 one day, -5 the next: a total-only check would call this perfect.
    assert wape([10, 10], [15, 5]) == pytest.approx(0.5)


# ---- 28-day average ---------------------------------------------------------


def test_average_28_forecasts_the_daily_average_of_the_last_28_days():
    units = [100] * 10 + [2] * 14 + [4] * 14  # older days are ignored
    assert average_28(history(units), horizon=3) == [3.0, 3.0, 3.0]


def test_average_28_skips_days_the_product_could_not_be_bought():
    # 14 days selling 4, then 14 days out of stock: demand was 4 a day, not 2.
    units = [4] * 14 + [0] * 14
    usable = [True] * 14 + [False] * 14
    assert average_28(history(units, usable), horizon=2) == [4.0, 4.0]


def test_average_28_with_less_history_uses_what_there_is():
    assert average_28(history([1, 2, 3]), horizon=1) == [2.0]


def test_average_28_with_no_usable_day_forecasts_zero():
    assert average_28(history([0, 0], [False, False]), horizon=2) == [0.0, 0.0]


# ---- last season ------------------------------------------------------------


def test_last_season_repeats_the_same_days_52_weeks_earlier():
    # 364 days back, not 365: day n of the forecast falls on the same weekday.
    units = list(range(400))  # day k sold k units
    # The forecast starts on day 400 -> same days a season ago are 36, 37, 38.
    assert last_season(history(units), horizon=3) == [36.0, 37.0, 38.0]


def test_last_season_needs_a_full_season_of_history():
    assert last_season(history([1] * 363), horizon=28) is None


# ---- the time split ---------------------------------------------------------


def test_window_starts_cut_the_end_of_the_data_into_28_day_windows():
    # Windows end on the last day; each forecast uses only the days before it.
    assert window_starts(date(2011, 12, 8), windows=2) == [date(2011, 10, 14), date(2011, 11, 11)]


# ---- scoring one window -----------------------------------------------------


def test_score_counts_only_days_with_real_demand():
    # Day 2 the store was closed: no sale there is not an error to punish.
    actual = {"a": history([3, 0, 1], [True, False, True])}
    past = {"a": history([2, 2])}  # 28-day average -> 2 a day
    score = score_window(past, actual, {"avg": average_28}, horizon=3)["avg"]
    assert score.abs_error == pytest.approx(2.0)  # |3-2| + |1-2|
    assert score.actual == 4
    assert score.wape_daily == pytest.approx(0.5)
    # Over the window: sold 4, forecast 2 + 2 = 4 -> no error in the total.
    assert score.total_abs_error == pytest.approx(0.0)
    assert score.wape_total == pytest.approx(0.0)


def test_score_adds_products_together_before_dividing():
    actual = {"a": history([10, 10]), "b": history([0, 2])}
    past = {"a": history([10]), "b": history([4])}
    score = score_window(past, actual, {"avg": average_28}, horizon=2)["avg"]
    # a: errors 0 + 0; b: |0-4| + |2-4| = 6. Sales 22 -> 6/22, not the mean of 0 and 3.
    assert score.wape_daily == pytest.approx(6 / 22)
    assert score.products == 2


def test_a_method_that_cannot_forecast_falls_back_to_the_28_day_average():
    # A product younger than a season has no "last season": it is still forecast,
    # with the 28-day average, and the fallback is counted for the results table.
    actual = {"new": history([3, 3])}
    past = {"new": history([3] * 10)}
    score = score_window(past, actual, {"season": last_season}, horizon=2)["season"]
    assert score.fallbacks == 1
    assert score.abs_error == pytest.approx(0.0)


def test_scores_of_several_windows_add_up():
    total = Score()
    total.add(Score(abs_error=2, actual=10, total_abs_error=1, products=1, fallbacks=0))
    total.add(Score(abs_error=4, actual=10, total_abs_error=3, products=2, fallbacks=1))
    assert total.wape_daily == pytest.approx(6 / 20)
    assert total.wape_total == pytest.approx(4 / 20)
    assert (total.products, total.fallbacks) == (3, 1)
