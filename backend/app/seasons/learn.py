"""Each store's own seasons (S-5.2, intent §6 type 5): when a product's sales rise in
THIS store, and by how much, learned from at least a year of its own history. Pure:
no database, no clock (today is passed in), no LLM.

1. Daily -> monthly (month_units). Only full calendar months, the last 24 before
   today's month. A month counts only its usable days (store open, could be bought:
   the same rule as the forecast) and is scaled to a full month:
       month units = units on usable days / usable days × days in the month
   so a month half out of stock is not read as "off season". A month with fewer than
   MIN_USABLE_DAYS usable days is missing (too little to say anything).
2. learn_season: at least MIN_MONTHS (12) months that are not missing, else None.
   seasonal index of a calendar month = its mean (over the years we have) / the mean
   of the calendar-month means. The season is the contiguous run of months (wrapping
   Dec -> Jan) with index >= SEASON_INDEX around the month with the highest index;
   uplift = the mean index of those months, 2 places. No month >= SEASON_INDEX -> None.
   Hand numbers: 12 months of 10 with Nov–Feb at 30 -> overall (8×10 + 4×30)/12 = 16.67;
   30 / 16.67 = 1.80 -> Nov–Feb, uplift 1.80.
3. usable_for_guard: may the reorder guard use it? Only a run of >= 2 months
   (controller's ruling, fix round 1): on Online Retail II 96 of 167 learned seasons
   were one month, lumpy wholesale orders, not seasons. learn_season still returns
   one-month results: the Seasons screen shows them, marked "probably noise".
4. learned_inputs: the reorder guard's (season_end, in_season) from a learned season.

Claude's calls:
- SEASON_INDEX = 1.5 (the plan's call): sales at least half again above an ordinary
  month. MIN_USABLE_DAYS = 10: a third of a month.
- The overall mean is the mean of the calendar-month means, so a calendar month we
  have twice (24 months of history) does not count double. For 12 months it is the
  plain mean (the plan's hand numbers).
- Several runs: the one around the peak month (the clearest season); a tie for the
  peak -> the earliest calendar month. A calendar month we have no value for is not
  in any run (we do not know its index).
- Exact fractions inside (an index of exactly 1.5 is in), Decimal out.
"""

import calendar
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

MIN_MONTHS = 12
WINDOW_MONTHS = 24
MIN_USABLE_DAYS = 10
SEASON_INDEX = Fraction(3, 2)


@dataclass(frozen=True)
class LearnedSeason:
    start_month: int  # 1..12, the first month of the season
    end_month: int  # 1..12, the last (may be smaller than start_month: wraps the year)
    uplift: Decimal  # mean seasonal index of the season's months, 2 places
    months_of_history: int  # months that were not missing


def add_months(first: date, n: int) -> date:
    index = first.year * 12 + first.month - 1 + n
    return date(index // 12, index % 12 + 1, 1)


def month_units(days: Iterable[tuple[date, int, bool]], today: date) -> list[tuple[date, Decimal]]:
    """(first day of month, scaled units) for the full months of the last 24, oldest
    first, missing months left out. days: (day, units sold, usable), one per day; a
    day without an entry is not usable."""
    this_month = today.replace(day=1)
    first = add_months(this_month, -WINDOW_MONTHS)
    units: dict[date, int] = defaultdict(int)
    usable: dict[date, int] = defaultdict(int)
    for day, sold, ok in days:
        month = day.replace(day=1)
        if ok and first <= month < this_month:
            units[month] += sold
            usable[month] += 1
    out = []
    for month in sorted(usable):
        if usable[month] >= MIN_USABLE_DAYS:
            length = calendar.monthrange(month.year, month.month)[1]
            out.append((month, Decimal(units[month]) * length / usable[month]))
    return out


def season_months(start_month: int, end_month: int) -> list[int]:
    """The months from start to end, both included, wrapping Dec -> Jan."""
    months, month = [start_month], start_month
    while month != end_month:
        month = month % 12 + 1
        months.append(month)
    return months


def learn_season(monthly_units: Sequence[tuple[date, Decimal | int]]) -> LearnedSeason | None:
    """The product's own season, or None (fewer than 12 months, or no clear season).
    monthly_units: (any day of the month, units), one entry per month (month_units)."""
    if len(monthly_units) < MIN_MONTHS:
        return None
    values: dict[int, list[Fraction]] = defaultdict(list)
    for day, units in monthly_units:
        values[day.month].append(Fraction(units))
    means = {m: sum(v) / len(v) for m, v in values.items()}
    overall = sum(means.values()) / len(means)
    if overall <= 0:
        return None
    index = {m: mean / overall for m, mean in means.items()}
    peak = min(index, key=lambda m: (-index[m], m))
    if index[peak] < SEASON_INDEX:
        return None

    def high(month: int) -> bool:
        return month in index and index[month] >= SEASON_INDEX

    start = end = peak
    while high((start - 2) % 12 + 1) and (start - 2) % 12 + 1 != peak:
        start = (start - 2) % 12 + 1
    while high(end % 12 + 1) and end % 12 + 1 != start:
        end = end % 12 + 1
    run = season_months(start, end)
    uplift = sum(index[m] for m in run) / len(run)
    exact = Decimal(uplift.numerator) / Decimal(uplift.denominator)
    return LearnedSeason(
        start_month=start,
        end_month=end,
        uplift=exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        months_of_history=len(monthly_units),
    )


MIN_GUARD_MONTHS = 2


def usable_for_guard(learned: LearnedSeason) -> bool:
    """True when the season is strong enough for the reorder guard: >= 2 months."""
    return len(season_months(learned.start_month, learned.end_month)) >= MIN_GUARD_MONTHS


def learned_inputs(start_month: int, end_month: int, today: date) -> tuple[date | None, bool]:
    """(season_end, in_season) for the reorder guard (app/reorder/plan.py).

    Inside the season: its end is the last day of end_month, this year or, when the
    season wraps the new year and today is before it, next year. Outside: (None, False).
    Dec–Feb at 2027-03-05 -> (None, False); Nov–Apr at 2027-03-25 -> (2027-04-30, True).
    """
    if today.month not in season_months(start_month, end_month):
        return None, False
    # Inside a season that wraps (Nov–Feb) in Nov or Dec: it ends next year.
    year = today.year + 1 if end_month < today.month else today.year
    return date(year, end_month, calendar.monthrange(year, end_month)[1]), True
