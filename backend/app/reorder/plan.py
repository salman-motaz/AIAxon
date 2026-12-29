"""The reorder plan (S-3.2 + S-3.3): should the owner order now, and how many units?

  reorder point  = lead time + REVIEW_DAYS
  no plan        if the rate is unknown (<= 0) or days of cover >= reorder point
  order          = ceil(rate × (L + C) − stock)        (L lead time, C cover target)

then the guards (app/reorder/guard.py) can only make it smaller:
  - falling trend: rate used = the recent 7-day rate      (cap_reason 'falling')
  - season ending: only the rest of the season's demand   (cap_reason 'season_ending')
    If both apply, the falling rate is used first and then the season cap; the reason
    shown is 'season_ending' (the stronger one: the owner sees the season end date).
  - out of season / season over before the delivery arrives -> no plan.
  - falling trend with a recent rate of 0 -> no plan ('recent_sales_stopped').

Negative stock (oversold, Shopify allows it): the units are already sold and owed to
customers, so they are added to the order. Uncapped: rate × (L + C) − (−5) adds 5.
Season cap: backordered units + the season demand from arrival (stock −5, rate 4,
5 days left after arrival -> 5 + 20 = 25).

Season not confirmed by the owner (no tag, or only the LLM's suggestion; phase-3
review C-1): the guard above cannot be trusted to know the season, so the order is
also capped to a short cover, the demand until the next look (L + REVIEW_DAYS):
  order = min(order, ceil(rate × (L + REVIEW_DAYS) − stock))     (cap 'season_unconfirmed')
If the season cap is already smaller, it stays 'season_ending'.

An order of 0 or less is no plan (None). `blocked_reason(i)` says WHY there is no
plan, so callers and tests can tell "enough stock" from "the season is over".

REVIEW_DAYS = 7 is Claude's call: the owner looks at decisions about once a week, so
we warn a week before the stock would run out before a delivery could arrive.

Decimal everywhere; the order quantity is rounded UP to whole units (half an
umbrella can't be ordered, and rounding down would leave the last day short).
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from app.reorder import guard
from app.reorder.cover import days_of_cover

REVIEW_DAYS = 7

# out of season is never a cap: it is a blocked_reason (no plan at all)
CapReason = Literal["season_ending", "falling", "season_unconfirmed"]

# blocked_reason codes besides the season ones in guard.py
NO_RATE = "no_rate"
ENOUGH_COVER = "enough_cover"
NOTHING_TO_ORDER = "nothing_to_order"
RECENT_SALES_STOPPED = "recent_sales_stopped"


@dataclass(frozen=True)
class ReorderInput:
    stock: int
    daily_rate: Decimal
    lead_time_days: int
    cover_target_days: int
    season: str | None
    today: date
    trend: str
    # The guard inputs have NO defaults on purpose: a caller that forgets one would
    # silently switch a guard off (121 umbrellas at the end of winter).
    # usable-day mean of the last 7 days (the caller computes it); None = unknown
    recent_rate: Decimal | None
    # from app/seasons/calendar.py, or the store's own season (app/seasons/learn.py),
    # computed by the caller; ignored for None / 'all_year'
    season_end: date | None
    in_season: bool
    # Did the OWNER confirm the season (all_year included)? False -> short-cover cap.
    season_confirmed: bool

    def __post_init__(self) -> None:
        if self.lead_time_days < 1:
            raise ValueError("lead_time_days must be >= 1")
        if self.cover_target_days < 1:
            raise ValueError("cover_target_days must be >= 1")
        if self.daily_rate < 0:
            raise ValueError("daily_rate must be >= 0")


@dataclass(frozen=True)
class ReorderPlan:
    order_quantity: int
    days_of_cover: Decimal
    capped: bool
    cap_reason: CapReason | None
    season_end: date | None
    daily_rate_used: Decimal


def _ceil(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def _evaluate(i: ReorderInput) -> tuple[ReorderPlan | None, str | None]:
    """(plan, None) or (None, why there is no plan)."""
    if i.daily_rate <= 0:
        return None, NO_RATE

    rate = i.daily_rate
    reason: CapReason | None = None
    slower = guard.falling_rate(i.trend, i.daily_rate, i.recent_rate)
    if slower is not None:
        if slower <= 0:
            return None, RECENT_SALES_STOPPED
        rate, reason = slower, "falling"

    cover = days_of_cover(i.stock, rate)
    if cover is None:  # cannot happen: rate > 0 was checked above
        return None, NO_RATE
    if cover >= i.lead_time_days + REVIEW_DAYS:
        return None, ENOUGH_COVER

    horizon = i.lead_time_days + i.cover_target_days
    needed = rate * horizon - i.stock
    season_end = None

    if guard.is_seasonal(i.season):
        season_end = i.season_end
        arrival = i.today + timedelta(days=i.lead_time_days)
        blocked = guard.season_block(arrival, i.season_end, i.in_season)
        if blocked is not None:
            return None, blocked
        if i.season_end is not None and guard.season_ends_in_horizon(
            i.today, i.season_end, horizon
        ):
            capped = guard.season_capped_demand(
                i.stock, rate, i.lead_time_days, arrival, i.season_end
            )
            if capped < needed:
                needed, reason = capped, "season_ending"

    if not i.season_confirmed:
        short = rate * (i.lead_time_days + REVIEW_DAYS) - i.stock
        if short < needed:
            needed, reason = short, "season_unconfirmed"

    quantity = _ceil(needed)
    if quantity <= 0:
        return None, NOTHING_TO_ORDER
    return (
        ReorderPlan(
            order_quantity=quantity,
            days_of_cover=cover,
            capped=reason is not None,
            cap_reason=reason,
            season_end=season_end,
            daily_rate_used=rate,
        ),
        None,
    )


def reorder_plan(i: ReorderInput) -> ReorderPlan | None:
    """The order to suggest now, or None (see blocked_reason for why)."""
    return _evaluate(i)[0]


def blocked_reason(i: ReorderInput) -> str | None:
    """Why reorder_plan(i) is None: 'no_rate', 'recent_sales_stopped', 'enough_cover',
    'out_of_season', 'season_over_before_delivery' or 'nothing_to_order'.
    None when there is a plan."""
    return _evaluate(i)[1]
