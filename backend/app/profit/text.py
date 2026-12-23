"""How profit numbers are written for the owner: one definition, used by the Profit
screen (app/profit/routes.py) and the profit decisions (app/profit/decisions.py), so
a decision always shows exactly the digits the screen shows.

Rounding is only for showing: flags and decisions are decided on the exact numbers.
"""

from decimal import ROUND_HALF_UP, Decimal

from app.money.vat import money


def percent_text(rate: Decimal) -> str:
    """A rate as a plain percent: 0.18 -> "18", 0.10 -> "10", 0.075 -> "7.5"."""
    # normalize() drops trailing zeros (18.00 -> 18); :f never writes "1E+1".
    return f"{(rate * 100).normalize():f}"


def margin_text(margin: Decimal | None) -> str | None:
    """A margin as a percent with one decimal: 0.14271 -> "14.3". Display only."""
    if margin is None:
        return None
    shown = (margin * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    # A tiny loss rounds to "-0.0": show "0.0" (the flag still says "loss").
    return str(abs(shown) if shown == 0 else shown)


def money_or_none(value: Decimal | None) -> str | None:
    """Money rounded to 0.01 half up: -12.204 -> "-12.20". Never "-0.00"."""
    # None = no cost known: the screen says "cost missing", never shows 0.
    if value is None:
        return None
    shown = money(value)
    return str(abs(shown) if shown == 0 else shown)
