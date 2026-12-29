"""Each store's own seasons, the pure part (S-5.2, type 5): app/seasons/learn.py.

Hand numbers (phase-5-6 Task 5.1):
  12 months of 10 units with Nov–Feb at 30 -> overall mean = (8×10 + 4×30)/12 = 16.67;
  index 30/16.67 = 1.8 >= 1.5 -> season Nov–Feb, uplift 1.80; the other months
  10/16.67 = 0.6. Flat 10s -> None; 11 months -> None.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.seasons.learn import (
    LearnedSeason,
    learn_season,
    learned_inputs,
    month_units,
    season_months,
    usable_for_guard,
)
from scripts.seed_demo_store import PRODUCTS, generate_orders


def months(first: date, values):
    """(first day of month, units) for consecutive months from `first`."""
    out, year, month = [], first.year, first.month
    for value in values:
        out.append((date(year, month, 1), value))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return out


def nov_to_feb_at_30():
    # Jan 2026 .. Dec 2026: Jan, Feb, Nov, Dec = 30, the rest 10
    return months(date(2026, 1, 1), [30, 30, 10, 10, 10, 10, 10, 10, 10, 10, 30, 30])


def test_the_hand_numbers_nov_to_feb_uplift_1_80():
    assert learn_season(nov_to_feb_at_30()) == LearnedSeason(
        start_month=11, end_month=2, uplift=Decimal("1.80"), months_of_history=12
    )


def test_flat_sales_have_no_season():
    assert learn_season(months(date(2026, 1, 1), [10] * 12)) is None


def test_eleven_months_are_not_enough():
    assert learn_season(nov_to_feb_at_30()[1:]) is None


def test_no_sales_at_all_is_no_season():
    assert learn_season(months(date(2026, 1, 1), [0] * 12)) is None


def test_the_order_of_the_months_does_not_matter():
    assert learn_season(list(reversed(nov_to_feb_at_30()))) == learn_season(nov_to_feb_at_30())


def test_two_years_average_each_calendar_month():
    # 24 months: year 1 Jul = 40, year 2 Jul = 20 -> Jul mean 30; the rest 10.
    # Calendar means: 11 × 10 + 30 -> overall 140/12 = 11.67; Jul 30/11.67 = 2.57.
    values = [10] * 24
    values[6], values[18] = 40, 20
    found = learn_season(months(date(2025, 1, 1), values))
    assert found == LearnedSeason(7, 7, Decimal("2.57"), 24)


def test_the_run_around_the_peak_is_the_season():
    # Two runs: Mar (index 1.5+) and Aug–Sep (higher): the one with the peak wins.
    # Values: Mar 20, Aug 40, Sep 30, the rest 10: overall (9×10+20+40+30)/12 = 15;
    # Mar 20/15 = 1.33 (< 1.5, not a season); Aug 2.67, Sep 2.0 -> Aug–Sep, (2.67+2)/2 = 2.33.
    values = [10, 10, 20, 10, 10, 10, 10, 40, 30, 10, 10, 10]
    assert learn_season(months(date(2026, 1, 1), values)) == LearnedSeason(
        8, 9, Decimal("2.33"), 12
    )


def test_a_missing_calendar_month_breaks_the_run():
    # 12 months present but no December at all (Nov 2025 .. Nov 2026 without Dec 2025):
    # Nov 30 (twice), Jan 30, Feb 30, the rest 10; Dec is unknown, so Nov and Jan–Feb
    # are not one run. Calendar means: Nov 30, Jan 30, Feb 30, 8 × 10 -> 170/11 = 15.45.
    # Nov, Jan, Feb = 1.94 each; the peak is the first of them (Jan): run Jan–Feb.
    data = [(date(2025, 11, 1), 30)] + months(
        date(2026, 1, 1), [30, 30, 10, 10, 10, 10, 10, 10, 10, 10, 30]
    )
    assert learn_season(data) == LearnedSeason(1, 2, Decimal("1.94"), 12)


# ---- daily -> monthly ----------------------------------------------------------------


def every_day(first: date, last: date, units=1, usable=True):
    day, out = first, []
    while day <= last:
        out.append((day, units, usable))
        day += timedelta(days=1)
    return out


def test_months_are_scaled_from_usable_days_so_a_stock_out_is_not_off_season():
    # March 2026: 15 usable days selling 2 a day, then 16 days out of stock (usable False,
    # 0 sold) -> 30 units / 15 usable days × 31 days = 62, as if it had stock all month.
    days = every_day(date(2026, 3, 1), date(2026, 3, 15), units=2) + every_day(
        date(2026, 3, 16), date(2026, 3, 31), units=0, usable=False
    )
    assert month_units(days, today=date(2026, 4, 10)) == [(date(2026, 3, 1), Decimal(62))]


def test_a_month_with_fewer_than_10_usable_days_is_missing():
    # 9 usable days in April: missing; 10 usable days in May: 10 × 3 / 10 × 31 = 93.
    days = every_day(date(2026, 4, 22), date(2026, 4, 30), units=3) + every_day(
        date(2026, 5, 1), date(2026, 5, 10), units=3
    )
    assert month_units(days, today=date(2026, 6, 1)) == [(date(2026, 5, 1), Decimal(93))]


def test_only_full_months_of_the_last_24_count():
    # Days from 2024-01-01 to 2026-06-15, today 2026-06-16: June 2026 is not over (left
    # out); the 24 full months before it are Jun 2024 .. May 2026.
    found = month_units(every_day(date(2024, 1, 1), date(2026, 6, 15)), today=date(2026, 6, 16))
    assert len(found) == 24
    assert (found[0][0], found[-1][0]) == (date(2024, 6, 1), date(2026, 5, 1))
    assert found[0][1] == Decimal(30)  # June: 1 a day × 30 days


def test_a_day_with_no_row_is_not_usable():
    # Only the first 12 days of January have rows: 12 × 1 / 12 × 31 = 31.
    days = every_day(date(2026, 1, 1), date(2026, 1, 12))
    assert month_units(days, today=date(2026, 2, 1)) == [(date(2026, 1, 1), Decimal(31))]


# ---- the guard's inputs -------------------------------------------------------------


def test_season_months_wrap_over_the_new_year():
    assert season_months(11, 2) == [11, 12, 1, 2]
    assert season_months(5, 9) == [5, 6, 7, 8, 9]
    assert season_months(7, 7) == [7]


@pytest.mark.parametrize(
    ("start", "end", "today", "expected"),
    [
        # Dec–Feb, today 2027-03-05: out of the store's season.
        (12, 2, date(2027, 3, 5), (None, False)),
        # Nov–Apr at 2027-03-25: ends 04-30 (not the calendar's 03-31).
        (11, 4, date(2027, 3, 25), (date(2027, 4, 30), True)),
        # Nov–Feb in December: ends next year, February's last day.
        (11, 2, date(2026, 12, 10), (date(2027, 2, 28), True)),
        (11, 2, date(2027, 12, 10), (date(2028, 2, 29), True)),  # leap year
        (5, 9, date(2027, 9, 30), (date(2027, 9, 30), True)),
        (5, 9, date(2027, 10, 1), (None, False)),
    ],
)
def test_learned_inputs(start, end, today, expected):
    assert learned_inputs(start, end, today) == expected


# ---- the demo store -----------------------------------------------------------------


def test_the_demo_umbrellas_learn_november_to_march():
    """400 days of the demo store's generated umbrella sales (scripts/seed_demo_store.py,
    WINTER weights 0.7 / 1.0 / 1.0 / 1.0 / 0.8): a season of Nov–Mar, like the calendar's."""
    (umbrella,) = [p for p in PRODUCTS if p.handle == "umbrella"]
    today = date(2026, 12, 29)
    first = today - timedelta(days=400)
    orders = generate_orders((umbrella,), first, today - timedelta(days=1))
    sold: dict[date, int] = {}
    for order in orders:
        day = order.processed_at.date()
        sold[day] = sold.get(day, 0) + sum(line.quantity for line in order.lines)
    days = [(d, sold.get(d, 0), True) for d, _, _ in every_day(first, today - timedelta(days=1))]
    found = learn_season(month_units(days, today))
    assert found is not None
    assert (found.start_month, found.end_month) == (11, 3)
    assert found.uplift > Decimal("1.5")


def test_only_a_run_of_at_least_2_months_is_usable_for_the_guard():
    assert usable_for_guard(LearnedSeason(11, 2, Decimal("1.80"), 12))
    assert usable_for_guard(LearnedSeason(12, 1, Decimal("1.55"), 24))  # wraps: 2 months
    assert not usable_for_guard(LearnedSeason(4, 4, Decimal("1.80"), 24))
