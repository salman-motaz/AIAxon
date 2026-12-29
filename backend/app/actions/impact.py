"""The real impact of a past discount (M-6.1, intent §9): an estimate, not a promise.

Pure code: no database, network or clock (intent §14 rule 3). The caller
(app/actions/impact_load.py) reads the product's days from mart.daily_sales.

  baseline per day = mean units on the USABLE days of the 28 days before the discount
  expected         = baseline per day × usable days during the discount
  impact           = actual units on those same usable days − expected

A usable day: the store was open and the product could be bought (the S-2.1 marks).
An out-of-stock day is left out on both sides: 0 sales on an empty shelf is not "no
demand", and counting it would make a discount look like it lost sales.

Unknown (never a number) when:
  too_short        the discount ran fewer than 14 full days
  few_usable_days  it ran 14 days or more, but fewer than 14 of them were usable
                   (out of stock, the store closed, or no data)
  no_baseline      no usable day in the 28 days before: nothing to compare with
                   (checked after the two above)

Claude's calls (not in the intent; change them here):
- The day the discount was made is half before and half after it: it is in neither
  window. "During" starts the next day and ends on `last_day` (the caller gives the
  day before the undo, or yesterday).
- It is "what sold more than usual", not "because of the discount": a season, an ad or
  a holiday in the same days counts too. The screen says "estimate".
- Rounded only for showing: baseline per day 2 places, expected and impact 1 place,
  each from the exact numbers.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

BASELINE_DAYS = 28
MIN_DAYS_DURING = 14


@dataclass(frozen=True)
class SalesDay:
    units: int  # units sold that day (all variants of the product)
    usable: bool  # store open and the product could be bought


@dataclass(frozen=True)
class DiscountImpact:
    known: bool
    reason: str | None  # why unknown: 'too_short' | 'few_usable_days' | 'no_baseline'
    usable_days_before: int
    usable_days_during: int
    baseline_per_day: Decimal | None  # units a day before the discount, 2 places
    expected_units: Decimal | None  # baseline × usable days during, 1 place
    actual_units: int | None  # sold on the usable days during
    impact: Decimal | None  # actual − expected, 1 place (may be negative)


def _round(value: Decimal, places: str) -> Decimal:
    return value.quantize(Decimal(places), rounding=ROUND_HALF_UP)


def _usable(days: Mapping[date, SalesDay], first: date, last: date) -> list[int]:
    """Units of each usable day in [first, last]. A day with no row is not usable."""
    units = []
    day = first
    while day <= last:
        entry = days.get(day)
        if entry is not None and entry.usable:
            units.append(entry.units)
        day += timedelta(days=1)
    return units


def discount_impact(
    days: Mapping[date, SalesDay], done_day: date, last_day: date
) -> DiscountImpact:
    """The impact of a discount made on `done_day`, counted until `last_day` (included)."""
    before = _usable(days, done_day - timedelta(days=BASELINE_DAYS), done_day - timedelta(days=1))
    first_during = done_day + timedelta(days=1)
    during = _usable(days, first_during, last_day)
    days_during = max((last_day - first_during).days + 1, 0)

    def unknown(reason: str) -> DiscountImpact:
        return DiscountImpact(False, reason, len(before), len(during), None, None, None, None)

    if days_during < MIN_DAYS_DURING:
        return unknown("too_short")
    if len(during) < MIN_DAYS_DURING:
        return unknown("few_usable_days")
    if not before:
        return unknown("no_baseline")

    per_day = Decimal(sum(before)) / len(before)
    expected = per_day * len(during)
    actual = sum(during)
    return DiscountImpact(
        known=True,
        reason=None,
        usable_days_before=len(before),
        usable_days_during=len(during),
        baseline_per_day=_round(per_day, "0.01"),
        expected_units=_round(expected, "0.1"),
        actual_units=actual,
        impact=_round(actual - expected, "0.1"),
    )
