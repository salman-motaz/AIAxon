"""The demand forecast model (S-2.3): features, training rows and the fitted model.

Numbers in the feature and row tests are worked out by hand. The model tests use
synthetic data with a clear weekday pattern, so we know what it must learn.
"""

import math
from datetime import date, timedelta

import numpy as np
import pytest

from app.forecast.model import (
    FEATURES,
    closed_weekdays,
    origin_features,
    store_daily,
    train,
    training_rows,
)
from app.forecast.simple import History


def history(units, usable=None):
    return History(units=units, usable=usable if usable is not None else [True] * len(units))


def feature(values, name):
    return values[FEATURES.index(name)]


# ---- closed weekdays --------------------------------------------------------

LAST_DAY = date(2024, 3, 31)  # a Sunday
LAST_SATURDAY = date(2024, 3, 30)


def saturdays(count, newest=LAST_SATURDAY):
    return [newest - timedelta(weeks=n) for n in range(count)]


def test_closed_every_saturday_for_8_weeks_is_a_closed_weekday():
    assert closed_weekdays(saturdays(8), LAST_DAY) == {5}


def test_closed_on_5_of_the_last_8_saturdays_is_not_enough():
    assert closed_weekdays(saturdays(5), LAST_DAY) == set()


def test_closed_on_6_of_the_last_8_saturdays_is_enough():
    assert closed_weekdays(saturdays(6), LAST_DAY) == {5}


def test_closures_older_than_8_weeks_do_not_count():
    # 8 closed Saturdays, but all of them before the last 8 Saturdays.
    old = saturdays(8, newest=LAST_SATURDAY - timedelta(weeks=8))
    assert closed_weekdays(old, LAST_DAY) == set()


# ---- store totals -----------------------------------------------------------


def test_store_daily_aligns_histories_on_the_last_day():
    # [1,2,3] and [10,20] end the same day: 2+10 and 3+20 on the last two days.
    assert store_daily([history([1, 2, 3]), history([10, 20])]) == [1, 12, 23]


# ---- features known at the origin -------------------------------------------


def test_origin_features_of_a_short_history():
    units = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    usable = [True] * 7 + [False] + [True] * 2  # day 8 (8 units) could not be bought
    h = history(units, usable)
    f = origin_features(h, store_daily([h]))
    # last 7 days without the unusable one: (4+5+6+7+9+10) / 6
    assert feature(f, "mean_7") == pytest.approx(41 / 6)
    assert feature(f, "mean_28") == pytest.approx(47 / 9)  # (55 - 8) / 9
    assert feature(f, "mean_91") == pytest.approx(47 / 9)
    assert feature(f, "usable_share_28") == pytest.approx(9 / 10)  # 10 days available
    assert feature(f, "age_days") == 10
    assert feature(f, "store_mean_28") == pytest.approx(55 / 28)  # store counts every unit
    assert len(f) == len(FEATURES) - 3


def test_features_are_nan_when_there_is_nothing_to_average_or_compare():
    h = history([0, 0], [False, False])
    f = origin_features(h, store_daily([h]))
    assert math.isnan(feature(f, "mean_7"))
    assert math.isnan(feature(f, "mean_28"))
    assert math.isnan(feature(f, "mean_91"))
    assert math.isnan(feature(f, "ly_same"))  # shorter than a year
    assert math.isnan(feature(f, "ly_before"))
    assert math.isnan(feature(f, "store_ly_ratio"))


def test_ly_features_need_364_and_392_days():
    f = origin_features(history([1] * 364), [1] * 364)
    assert feature(f, "ly_same") == 1.0
    assert math.isnan(feature(f, "ly_before"))  # needs 392 days
    assert math.isnan(feature(origin_features(history([1] * 363), [1] * 363), "ly_same"))


def test_ly_features_on_a_400_day_history():
    units = list(range(400))  # day k sold k units
    h = history(units)
    f = origin_features(h, store_daily([h]))
    assert feature(f, "ly_same") == pytest.approx(49.5)  # days 36..63 -> (36 + 63) / 2
    assert feature(f, "ly_before") == pytest.approx(21.5)  # days 8..35 -> (8 + 35) / 2
    assert feature(f, "store_ly_ratio") == pytest.approx(49.5 / 21.5)


# ---- training rows ----------------------------------------------------------


def test_training_rows_follow_the_cut_rule_and_do_not_leak():
    # A: 400 days, all usable. Its cuts (400 - 28k) stay above 0 for all 13 origins:
    #    13 * 28 = 364 rows.
    # B: 60 days. k=1 cut 32, k=2 cut 4, k=3 cut -24 -> skipped. Targets are days 32..59
    #    and 4..31 = 56 days, minus day 40 which could not be bought = 55 rows.
    a_units = [1] * 400
    a_units[399] = 1000  # a spike on the very last day: only a target may see it
    b_usable = [True] * 60
    b_usable[40] = False
    b_usable[0:4] = [False] * 4  # history only, never a target
    histories = {"a": history(a_units), "b": history([2] * 60, b_usable)}

    x, y = training_rows(histories, date(2024, 1, 1))

    assert x.shape == (364 + 55, len(FEATURES))
    assert len(y) == len(x)
    assert (y == 1000).sum() == 1  # the spike is a target once ...
    assert np.nanmax(x[:, FEATURES.index("mean_7")]) < 1000  # ... and never a feature
    ages = x[:, FEATURES.index("age_days")]
    assert ages.max() == 372  # 400 - 28: the newest cut still ends 28 days early
    assert ages.min() == 4  # B's second cut


def test_training_rows_skip_products_with_an_empty_cut():
    # 20 days: even the first cut (20 - 28) is empty -> no rows at all.
    x, y = training_rows({"new": history([5] * 20)}, date(2024, 1, 1))
    assert x.shape == (0, len(FEATURES))
    assert len(y) == 0


def test_training_rows_have_the_target_day_columns():
    x, y = training_rows({"a": history([1] * 60)}, date(2024, 3, 4))  # a Monday
    # k=1: origin Feb 5 2024 (Monday), horizon_day 0 is a Monday of ISO week 6.
    first = x[0]
    assert first[FEATURES.index("horizon_day")] == 0
    assert first[FEATURES.index("weekday")] == 0
    assert first[FEATURES.index("week_of_year")] == 6
    assert x[:, FEATURES.index("horizon_day")].max() == 27


# ---- the fitted model -------------------------------------------------------

ORIGIN = date(2024, 1, 1)  # a Monday
DAYS = 730
WEEKDAY_UNITS = [6, 6, 6, 6, 2, 0, 3]  # Mon-Thu 6, Fri 2, Sat closed, Sun 3


def shop(products=20, days=DAYS):
    """Histories ending the day before ORIGIN; the store is closed on Saturdays."""
    first = ORIGIN - timedelta(days=days)
    dates = [first + timedelta(days=n) for n in range(days)]
    units = [WEEKDAY_UNITS[d.weekday()] for d in dates]
    usable = [d.weekday() != 5 for d in dates]
    closed = [d for d in dates if d.weekday() == 5]
    return {f"p{n}": history(units, usable) for n in range(products)}, closed


@pytest.fixture(scope="module")
def fitted():
    histories, closed = shop()
    return histories, train(histories, ORIGIN, closed)


def test_the_model_learns_the_weekday_pattern(fitted):
    histories, model = fitted
    forecast = model.forecast(histories["p0"])
    assert len(forecast) == 28
    assert forecast[0] > forecast[4]  # Monday (6 sold) above Friday (2 sold)
    assert forecast[0] > 4
    assert forecast[4] < 4


def test_closed_weekdays_are_forecast_as_exactly_zero(fitted):
    histories, model = fitted
    forecast = model.forecast(histories["p0"])
    saturdays_in_forecast = [5, 12, 19, 26]  # ORIGIN is a Monday
    assert all(forecast[n] == 0.0 for n in saturdays_in_forecast)


def test_the_28_day_total_is_close_to_the_truth(fitted):
    histories, model = fitted
    true_total = 4 * sum(WEEKDAY_UNITS)  # 4 full weeks = 4 x 29 = 116
    forecast = model.forecast(histories["p0"])
    assert sum(forecast) == pytest.approx(true_total, rel=0.15)
    assert all(type(value) is float and value >= 0 for value in forecast)


def test_forecast_many_gives_the_same_numbers_as_forecast(fitted):
    histories, model = fitted
    many = model.forecast_many(histories)
    assert set(many) == set(histories)
    for key, h in histories.items():
        assert many[key] == pytest.approx(model.forecast(h))


def test_a_young_product_still_gets_a_finite_forecast(fitted):
    _, model = fitted
    forecast = model.forecast(history([3, 0, 4, 2, 5]))
    assert len(forecast) == 28
    assert all(np.isfinite(value) and value >= 0 for value in forecast)


def test_the_model_knows_how_many_rows_it_learned_from(fitted):
    histories, model = fitted
    assert model.training_rows == len(training_rows(histories, ORIGIN)[1])


def test_train_without_any_sale_raises():
    histories, closed = shop(products=3)
    silent = {key: history([0] * DAYS, h.usable) for key, h in histories.items()}
    with pytest.raises(ValueError, match="not enough history to train"):
        train(silent, ORIGIN, closed)


def test_train_without_enough_days_raises():
    with pytest.raises(ValueError, match="not enough history to train"):
        train({"new": history([5] * 10)}, ORIGIN, [])
