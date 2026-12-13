"""Scoring forecasts with WAPE on a time split (S-2.2, intent §9.1).

Time split: hide the last weeks of history, forecast them from what came
before, and compare with what really sold. A random split would let the
method peek at the future; a forecast can only ever use the past.

The end of the data is cut into 28-day windows. Each window is forecast from
the days before it only, so the score covers several seasons, not one month.

Pure code: the caller loads the histories (scripts/backtest_simple.py).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from app.forecast.simple import HORIZON_DAYS, History, average_28

Method = Callable[[History, int], list[float] | None]


def wape(actual: Sequence[float], forecast: Sequence[float]) -> float | None:
    """Weighted Absolute Percentage Error: sum of |sold - forecast| / sum of sold.

    0 is perfect; 0.4 means the errors add up to 40% of what was sold. Unlike
    the plain percentage error, days with no sales don't divide by zero, and
    big sellers count more than products that sell one a month. None when
    nothing sold: there is nothing to compare with.
    """
    sold = sum(actual)
    if sold == 0:
        return None
    return sum(abs(a - f) for a, f in zip(actual, forecast, strict=True)) / sold


@dataclass
class Score:
    """One method's errors, added over products (and windows) before dividing."""

    abs_error: float = 0.0  # sum of |sold - forecast| per day
    actual: int = 0  # units sold on the days scored
    total_abs_error: float = 0.0  # sum per product of |sold - forecast| over the whole window
    products: int = 0  # product-windows forecast
    fallbacks: int = 0  # of those, forecast with the 28-day average instead

    @property
    def wape_daily(self) -> float | None:
        """Errors day by day: does the method know WHICH day it sells?"""
        return self.abs_error / self.actual if self.actual else None

    @property
    def wape_total(self) -> float | None:
        """Errors in the 4-week total: what matters for how much to order."""
        return self.total_abs_error / self.actual if self.actual else None

    def add(self, other: "Score") -> None:
        self.abs_error += other.abs_error
        self.actual += other.actual
        self.total_abs_error += other.total_abs_error
        self.products += other.products
        self.fallbacks += other.fallbacks


def window_starts(last_day: date, windows: int, horizon: int = HORIZON_DAYS) -> list[date]:
    """First day of each window, oldest first. The last window ends on last_day."""
    first = last_day - timedelta(days=horizon * windows - 1)
    return [first + timedelta(days=horizon * n) for n in range(windows)]


def score_window(
    histories: Mapping[str, History],
    actuals: Mapping[str, History],
    methods: Mapping[str, Method],
    horizon: int = HORIZON_DAYS,
) -> dict[str, Score]:
    """Score each method on one window.

    histories: each product's days before the window (what the method may see).
    actuals: the same products' days inside the window (what really sold).
    Only days with real demand are scored: on a closed day or a stock-out,
    zero sales says nothing about how many people wanted the product.
    """
    scores = {name: Score() for name in methods}
    for key, history in histories.items():
        actual = actuals[key]
        days = [n for n in range(horizon) if actual.usable[n]]
        sold = [actual.units[n] for n in days]
        for name, method in methods.items():
            score = scores[name]
            forecast = method(history, horizon)
            if forecast is None:  # e.g. no "last season" for a young product
                forecast = average_28(history, horizon)
                score.fallbacks += 1
            expected = [forecast[n] for n in days]
            score.abs_error += sum(abs(s - e) for s, e in zip(sold, expected, strict=True))
            score.actual += sum(sold)
            score.total_abs_error += abs(sum(sold) - sum(expected))
            score.products += 1
    return scores
