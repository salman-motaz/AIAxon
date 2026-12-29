"""Sales before and during an ad the owner marked (M-4.3). Pure code: no database,
network or clock.

The owner says "I ran an ad for product X from day A to day B". We compare:

  during  A .. B (the caller stops B at yesterday while the ad still runs: today is
          not over)
  before  the same number of days right before A

Per side, units and net sales (without VAT, after discounts: mart.daily_sales) per
USABLE day only. A day is not usable when the store was closed, the product could not
be bought (out of stock, likely out), or we have no row for it: a stock-out day sold 0
because there was nothing to sell, not because the ad failed (the same rule as the
forecast and the trend). Each side says how many of its days were usable, so the owner
sees when the comparison rests on a few days (plan review focus 4).

  difference = during per day - before per day
  percent    = difference / before per day x 100; None when before sold nothing (or
               had no usable day): there is nothing to divide by, never "infinite %"

Values are exact Decimals; the API rounds them for showing. This is what happened, not
what the ad caused: sales also move with seasons and chance, and the screen says so.
Stage 1 (intent §11, read-only ad results, app/ads/) adds the spend beside these numbers;
it does not change them.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal


@dataclass(frozen=True)
class DayRow:
    """One product's day: all its variants together."""

    day: date
    units: int
    net_sales: Decimal
    usable: bool


@dataclass(frozen=True)
class Side:
    first: date
    last: date  # first - 1 when the side has no days
    days: int
    usable_days: int
    units_per_day: Decimal | None  # None: no usable day
    net_sales_per_day: Decimal | None


@dataclass(frozen=True)
class Comparison:
    before: Side
    during: Side
    units_difference: Decimal | None
    units_percent: Decimal | None
    net_sales_difference: Decimal | None
    net_sales_percent: Decimal | None


def side(rows: dict[date, DayRow], first: date, count: int) -> Side:
    usable = [
        rows[first + timedelta(days=n)]
        for n in range(count)
        if first + timedelta(days=n) in rows and rows[first + timedelta(days=n)].usable
    ]
    n = len(usable)
    return Side(
        first=first,
        last=first + timedelta(days=count - 1),
        days=count,
        usable_days=n,
        units_per_day=Decimal(sum(r.units for r in usable)) / n if n else None,
        net_sales_per_day=sum((r.net_sales for r in usable), Decimal(0)) / n if n else None,
    )


def change(before: Decimal | None, during: Decimal | None) -> tuple[Decimal | None, ...]:
    if before is None or during is None:
        return None, None
    difference = during - before
    return difference, (difference / before * 100 if before > 0 else None)


def before_during(daily_rows: Iterable[DayRow], starts_on: date, ends_on: date) -> Comparison:
    """`ends_on` before `starts_on` (an ad that starts today) -> two sides of 0 days."""
    rows = {r.day: r for r in daily_rows}
    count = max((ends_on - starts_on).days + 1, 0)
    before = side(rows, starts_on - timedelta(days=count), count)
    during = side(rows, starts_on, count)
    units_difference, units_percent = change(before.units_per_day, during.units_per_day)
    sales_difference, sales_percent = change(before.net_sales_per_day, during.net_sales_per_day)
    return Comparison(
        before=before,
        during=during,
        units_difference=units_difference,
        units_percent=units_percent,
        net_sales_difference=sales_difference,
        net_sales_percent=sales_percent,
    )
