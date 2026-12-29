"""Sales trend of a variant (S-3.3): is it selling faster, slower, or the same?

We compare two windows of 28 days: the last 28 days ("recent") and the 28 before
them ("previous"). Each window's rate is the mean over its USABLE days only: a day
the variant was out of stock (or otherwise not usable) sold 0 because there was
nothing to sell, not because nobody wanted it, so counting it would show a fake
fall (intent §7: don't guess from bad data).

  unknown  previous window sold < 10 units, or a window has no usable day
           (too little to say anything)
  falling  recent <= 0.7 x previous
  rising   recent >= 1.3 x previous
  flat     otherwise

With a short history (e.g. 40 days) the "previous" window is shorter than 28 days
(12 here): the rate is still a mean of its usable days, and fewer than 10 units in it
gives 'unknown'.

The thresholds (28 days, 10 units, 0.7 / 1.3) are from the plan (phase-3, Task 3.2).
"""

from collections.abc import Sequence
from decimal import Decimal

WINDOW_DAYS = 28
MIN_PREVIOUS_UNITS = 10
FALLING_RATIO = Decimal("0.7")
RISING_RATIO = Decimal("1.3")


def _usable_rate(units: Sequence[int], usable: Sequence[bool]) -> tuple[Decimal | None, int]:
    """(mean units on usable days, total units on usable days); rate None if no usable day."""
    days = [u for u, ok in zip(units, usable, strict=True) if ok]
    if not days:
        return None, 0
    total = sum(days)
    return Decimal(total) / Decimal(len(days)), total


def trend_of(units: Sequence[int], usable: Sequence[bool]) -> str:
    """'rising' | 'falling' | 'flat' | 'unknown' from daily units, oldest day first.

    `units[k]` and `usable[k]` describe the same day; only the last 56 days are read.
    """
    if len(units) != len(usable):
        raise ValueError("units and usable must have the same length")
    recent_units, recent_ok = units[-WINDOW_DAYS:], usable[-WINDOW_DAYS:]
    end = max(len(units) - WINDOW_DAYS, 0)
    start = max(end - WINDOW_DAYS, 0)
    prev_units, prev_ok = units[start:end], usable[start:end]

    recent, _ = _usable_rate(recent_units, recent_ok)
    previous, previous_total = _usable_rate(prev_units, prev_ok)
    if recent is None or previous is None or previous_total < MIN_PREVIOUS_UNITS:
        return "unknown"
    if recent <= FALLING_RATIO * previous:
        return "falling"
    if recent >= RISING_RATIO * previous:
        return "rising"
    return "flat"
