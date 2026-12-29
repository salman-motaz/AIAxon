"""Trend detection (S-3.3): last 28 usable days vs the 28 before, hand numbers.

falling if recent <= 0.7 × previous; rising if >= 1.3 ×; unknown if previous < 10 units.
"""

from app.reorder.trend import trend_of


def _days(previous: list[int], recent: list[int]):
    units = previous + recent
    return units, [True] * len(units)


def test_falling():
    # previous 2/day, recent 1/day: 1 <= 0.7 × 2 = 1.4
    assert trend_of(*_days([2] * 28, [1] * 28)) == "falling"


def test_rising():
    # recent 3/day >= 1.3 × 2 = 2.6
    assert trend_of(*_days([2] * 28, [3] * 28)) == "rising"


def test_flat():
    assert trend_of(*_days([2] * 28, [2] * 28)) == "flat"


def test_unknown_when_previous_total_below_ten():
    # previous total 9 units
    previous = [1] * 9 + [0] * 19
    assert trend_of(*_days(previous, [3] * 28)) == "unknown"


def test_unknown_without_usable_days():
    units = [2] * 56
    assert trend_of(units, [False] * 28 + [True] * 28) == "unknown"
    assert trend_of(units, [True] * 28 + [False] * 28) == "unknown"


def test_unknown_with_too_short_history():
    assert trend_of([2] * 28, [True] * 28) == "unknown"


def test_stock_out_zeros_do_not_make_a_fall():
    # previous 2/day; recent: 14 days 2/day, then 14 days out of stock (0, not usable)
    # -> recent usable rate 2 -> flat, not falling
    units = [2] * 28 + [2] * 14 + [0] * 14
    usable = [True] * 42 + [False] * 14
    assert trend_of(units, usable) == "flat"
    # the same zeros counted as real days would look like a fall (1/day)
    assert trend_of(units, [True] * 56) == "falling"


def test_only_last_56_days_are_read():
    units = [100] * 30 + [2] * 28 + [2] * 28
    assert trend_of(units, [True] * len(units)) == "flat"
