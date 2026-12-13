"""Daily sales per variant, with stock-out and closed days marked (S-2.1).

Pure code: gets lists, returns rows; no database or clock (intent §14 rule 3).
app/sales/daily_job.py loads the inputs and saves the rows in mart.daily_sales.

Why the marks matter: the forecast (S-2.3) learns demand from these days. A
day with zero sales means "no demand" only if the product could be bought.

How a zero-sales stretch is judged when no stock snapshot exists (the past):
it is marked `likely_out` only if ALL of these hold:
  1. Unlikely by chance: at the usual pace of the 28 days before it, the chance
     of that many days with no sale is under 0.1% (Poisson: e^(−pace × days)).
     2 orders a day for 7 days -> e^−14, almost impossible. The pace counts
     orders, not units: one customer buying 24 at once is one event, and
     counting units would make the quiet days between bulk orders look
     impossible (on Online Retail II, units flagged 12.5% of all days, orders
     0.56%; S-2.2). And the usual pace is at
     least one order every 2 days: slower sellers have quiet months by chance
     too often to judge. (Measured on the dev store, whose products sell at
     most 0.13 a day: a 1% threshold without a minimum pace flagged 203 days
     where nothing was out of stock; these settings flag none.)
  2. Sales come back afterwards at least at half the earlier pace. When they
     don't, demand fell (end of season, dead stock); flagging it would teach
     the model that demand continued: "120 umbrellas at the end of winter".
  3. At most 6 weeks long: longer is a season, not a missing delivery.
  4. It ended before today: a stretch still going on is judged by stock now.
The same rule on the whole store's orders finds closed days (a holiday, a
break). A small store, where days without orders are normal, never gets one.
"""

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

WINDOW_DAYS = 28  # the usual pace is measured over this many days before a stretch
MAX_GAP_DAYS = 42  # longer than 6 weeks: a season, not a stock-out
CHANCE = 0.001  # below this chance, a stretch of no sales is "unusual"
MIN_PACE = 0.5  # orders per day; slower series are not judged at all
RESUME_SHARE = 0.5  # sales must come back at least at half the earlier pace

ZERO = Decimal("0")


@dataclass(frozen=True)
class VariantInfo:
    variant_id: UUID
    product_id: UUID
    first_day: date | None = None  # added to the store on this day (None: before the data)


@dataclass(frozen=True)
class SaleLine:
    variant_id: UUID
    day: date  # sale day in the store's time zone
    order_id: object
    quantity: int
    net_sales: Decimal  # without VAT, after discounts


@dataclass(frozen=True)
class ReturnLine:
    variant_id: UUID
    day: date  # return day in the store's time zone
    quantity: int
    value: Decimal  # money given back, without VAT


@dataclass(frozen=True)
class DayRow:
    variant_id: UUID
    product_id: UUID
    day: date
    units_sold: int
    orders: int
    net_sales: Decimal  # without VAT, after discounts, before returns
    units_returned: int
    returns_value: Decimal  # without VAT
    stock_end: int | None  # stock at the end of the day, if a snapshot exists
    stock_status: str  # in_stock / out_of_stock (snapshot) / likely_out (guess) / unknown
    store_closed: bool


def unusual_zero_days(units: Sequence[int]) -> set[int]:
    """Indexes of days inside zero-sales stretches that look like 'could not be bought'.

    units: orders per day (of one product, or of the whole store for closed days)."""
    flagged: set[int] = set()
    n = len(units)
    i = 0
    while i < n:
        if units[i] != 0:
            i += 1
            continue
        start = i
        while i < n and units[i] == 0:
            i += 1
        end = i  # the stretch is units[start:end]
        length = end - start
        if end == n or start < WINDOW_DAYS or length > MAX_GAP_DAYS:
            continue  # still going on / too little history before / a season
        pace_before = sum(units[start - WINDOW_DAYS : start]) / WINDOW_DAYS
        if pace_before < MIN_PACE or math.exp(-pace_before * length) >= CHANCE:
            continue  # too slow to judge, or this many quiet days is normal at this pace
        after = units[end : end + WINDOW_DAYS]
        pace_after = sum(after) / len(after)
        if pace_after < RESUME_SHARE * pace_before:
            continue  # sales did not come back: demand fell
        flagged.update(range(start, end))
    return flagged


def build_daily_sales(
    variants: Sequence[VariantInfo],
    sales: Sequence[SaleLine],
    returns: Sequence[ReturnLine],
    snapshots: dict[tuple[UUID, date], int],
    first_day: date,
    last_day: date,
) -> list[DayRow]:
    """One row per variant per day from first_day to last_day (both included)."""
    days = [first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)]
    position = {d: n for n, d in enumerate(days)}

    units = defaultdict(lambda: [0] * len(days))
    money = defaultdict(lambda: ZERO)
    orders = defaultdict(set)
    store_orders = [set() for _ in days]
    for sale in sales:
        if sale.day not in position:
            continue
        n = position[sale.day]
        units[sale.variant_id][n] += sale.quantity
        money[sale.variant_id, n] += sale.net_sales
        orders[sale.variant_id, n].add(sale.order_id)
        store_orders[n].add(sale.order_id)

    returned = defaultdict(int)
    returned_value = defaultdict(lambda: ZERO)
    for item in returns:
        if item.day in position:
            returned[item.variant_id, position[item.day]] += item.quantity
            returned_value[item.variant_id, position[item.day]] += item.value

    closed = unusual_zero_days([len(o) for o in store_orders])

    rows = []
    for variant in variants:
        series = units[variant.variant_id]
        start = position.get(variant.first_day, 0) if variant.first_day else 0
        if variant.first_day and variant.first_day > last_day:
            continue
        daily_orders = [len(orders.get((variant.variant_id, n), ())) for n in range(len(days))]
        guessed = unusual_zero_days(daily_orders[start:])
        for n in range(start, len(days)):
            stock = snapshots.get((variant.variant_id, days[n]))
            if stock is not None:
                status = "out_of_stock" if stock <= 0 else "in_stock"
            elif n in closed:
                status = "unknown"  # the whole store was closed: not this product's stock
            elif (n - start) in guessed:
                status = "likely_out"
            else:
                status = "unknown"
            key = (variant.variant_id, n)
            rows.append(
                DayRow(
                    variant_id=variant.variant_id,
                    product_id=variant.product_id,
                    day=days[n],
                    units_sold=series[n],
                    orders=len(orders[key]),
                    net_sales=money[key],
                    units_returned=returned[key],
                    returns_value=returned_value[key],
                    stock_end=stock,
                    stock_status=status,
                    store_closed=n in closed,
                )
            )
    return rows
