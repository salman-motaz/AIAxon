"""The guard (S-3.3): the rules that keep a reorder from being one an experienced
owner would call stupid (intent §10: "120 winter umbrellas when winter is about to
end", "200 more summer shirts when summer is about to end").

Two guards, both only ever make the order SMALLER:

1. Falling trend: if sales are falling and the last 7 usable days sold slower than
   the forecast rate, we plan with the slower recent rate (the forecast still
   remembers the good weeks).

2. Season: the season window comes from app/seasons/calendar.py; the caller passes
   `in_season` and `season_end` so this module stays pure.
   - not in season                         -> nothing to order ('out_of_season')
   - the delivery arrives after season end -> nothing to order
                                              ('season_over_before_delivery')
   - the season ends before the order's horizon (today + L + C) -> order only the
     demand from arrival (today + L) to the season end, inclusive, minus the stock
     still left at arrival: max(0, stock − rate × L), plus any backordered units
     (negative stock: already sold, owed to customers).
"""

from datetime import date, timedelta
from decimal import Decimal

ALL_YEAR = "all_year"
OUT_OF_SEASON = "out_of_season"
SEASON_OVER_BEFORE_DELIVERY = "season_over_before_delivery"


def falling_rate(trend: str, daily_rate: Decimal, recent_rate: Decimal | None) -> Decimal | None:
    """The slower recent rate when the trend is falling and recent < forecast, else None."""
    if trend == "falling" and recent_rate is not None and recent_rate < daily_rate:
        return recent_rate
    return None


def is_seasonal(season: str | None) -> bool:
    """No season or 'all_year' -> the season guard does not apply."""
    return season is not None and season != ALL_YEAR


def season_block(arrival: date, season_end: date | None, in_season: bool) -> str | None:
    """Why the season stops any order, or None. Only called for a seasonal product."""
    if not in_season:
        return OUT_OF_SEASON
    if season_end is not None and arrival > season_end:
        return SEASON_OVER_BEFORE_DELIVERY
    return None


def season_ends_in_horizon(today: date, season_end: date, horizon_days: int) -> bool:
    """True when the season ends before today + L + C (the uncapped order's horizon)."""
    return season_end < today + timedelta(days=horizon_days)


def season_capped_demand(
    stock: int, rate: Decimal, lead_time_days: int, arrival: date, season_end: date
) -> Decimal:
    """Units still needed for the rest of the season (exact, not rounded).

    Umbrellas, 12 days left: arrival 03-27, season ends 03-31 -> 5 days x 4 = 20;
    stock left at arrival max(0, 10 − 4 x 7) = 0 -> 20.
    """
    days = (season_end - arrival).days + 1
    left_at_arrival = max(Decimal(0), Decimal(stock) - rate * lead_time_days)
    # oversold units (negative stock) are owed to customers: order them too
    backordered = max(0, -stock)
    return backordered + rate * days - left_at_arrival
