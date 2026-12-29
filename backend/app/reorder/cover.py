"""Days of cover (S-3.2): how many days the stock lasts at the expected daily sales.

  days_of_cover = stock / daily_rate

The value is exact (Decimal); rounding for display is the caller's job. A rate of
zero or less means we don't know when the stock runs out, so there is no answer
(None) instead of an invented "infinite" number.
"""

from decimal import Decimal


def days_of_cover(stock: int, daily_rate: Decimal) -> Decimal | None:
    """14 units at 3.5 a day -> 4 days. Rate <= 0 -> None."""
    if daily_rate <= 0:
        return None
    return Decimal(stock) / daily_rate
