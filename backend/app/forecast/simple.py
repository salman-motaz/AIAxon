"""The two simple forecasting methods (S-2.2, intent §9.1).

The model (S-2.3) is only worth using if it beats these. Both get a product's
daily history up to the day before the forecast and return one number per
future day: units expected to sell.

Pure code: no database, no clock.
"""

from collections.abc import Sequence
from dataclasses import dataclass

HORIZON_DAYS = 28  # we forecast 4 weeks ahead (intent §9.1)
AVERAGE_DAYS = 28  # the 28-day average looks this far back
SEASON_DAYS = 364  # 52 weeks: the same weekday a year earlier (365 would shift it by one)


@dataclass(frozen=True)
class History:
    units: Sequence[int]  # units sold per day, oldest first; the last is the day before
    usable: Sequence[bool]  # True: store open and the product could be bought (S-2.1 marks)


def average_28(history: History, horizon: int = HORIZON_DAYS) -> list[float]:
    """The average of the last 28 days, the same for every future day.

    Days the product could not be bought (closed store, stock-out) are left
    out: a zero there is not low demand, and would pull the average down.
    """
    days = zip(history.units[-AVERAGE_DAYS:], history.usable[-AVERAGE_DAYS:], strict=True)
    sold = [units for units, usable in days if usable]
    rate = sum(sold) / len(sold) if sold else 0.0
    return [rate] * horizon


def last_season(history: History, horizon: int = HORIZON_DAYS) -> list[float] | None:
    """What sold on the same days 52 weeks earlier. None if the product is younger.

    Catches seasons (umbrellas in winter) that the 28-day average misses, but
    not a year-on-year rise or fall.
    """
    if len(history.units) < SEASON_DAYS:
        return None
    start = len(history.units) - SEASON_DAYS
    return [float(units) for units in history.units[start : start + horizon]]
