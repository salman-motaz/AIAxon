"""Read the days a discount's impact needs (M-6.1) and hand them to the pure code
(app/actions/impact.py). Call it inside store_session(store_id): Row-Level Security
then shows only that store's rows.

Which actions: kind 'discount' that were really made in the store (done_at set, status
'done' or 'undone'). A failed or planned one changed nothing: no impact to show.

The window during ends on the day before the undo (that day is half discounted), or
yesterday while the discount is still on (today is not over). Days are store-local,
as in mart.daily_sales.

The product's day is the sum over the discounted variants (planned['variants'], the
ones whose price we changed). It is usable only if the store was open and none of
those variants was out of stock that day: one size missing already lowers the sales,
so the day would make the discount look worse than it was.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.actions.impact import BASELINE_DAYS, DiscountImpact, SalesDay, discount_impact
from app.forecast.job import UNAVAILABLE

MADE_STATUSES = ("done", "undone")


def impact_json(impact: DiscountImpact, first: date, last: date) -> dict:
    """For the website: decimal strings, never floats; the window it was counted on."""

    def text_of(value):
        return None if value is None else str(value)

    return {
        "known": impact.known,
        "reason": impact.reason,
        "first_day": first.isoformat(),
        "last_day": last.isoformat(),
        "usable_days_before": impact.usable_days_before,
        "usable_days_during": impact.usable_days_during,
        "baseline_per_day": text_of(impact.baseline_per_day),
        "expected_units": text_of(impact.expected_units),
        "actual_units": impact.actual_units,
        "impact": text_of(impact.impact),
    }


async def days_of(
    conn: AsyncConnection, variants: list[UUID], first: date, last: date
) -> dict[date, SalesDay]:
    """The product's days in [first, last] from mart.daily_sales (see the module)."""
    units: dict[date, int] = defaultdict(int)
    usable: dict[date, bool] = {}
    for row in await conn.execute(
        text(
            "SELECT day, units_sold, stock_status, store_closed FROM mart.daily_sales"
            " WHERE variant_id = ANY(:variants) AND day >= :first AND day <= :last"
        ),
        {"variants": variants, "first": first, "last": last},
    ):
        units[row.day] += row.units_sold
        ok = not row.store_closed and row.stock_status not in UNAVAILABLE
        usable[row.day] = usable.get(row.day, True) and ok
    return {day: SalesDay(units[day], usable[day]) for day in usable}


async def discount_impacts(
    conn: AsyncConnection, actions: list[dict], now: datetime
) -> dict[UUID, dict]:
    """{action id: impact JSON} for every discount that was made in the store."""
    zone = ZoneInfo((await conn.execute(text("SELECT timezone FROM core.stores"))).scalar_one())
    yesterday = now.astimezone(zone).date() - timedelta(days=1)
    out = {}
    for action in actions:
        if action["kind"] != "discount" or action["done_at"] is None:
            continue
        if action["status"] not in MADE_STATUSES:
            continue
        variants = [UUID(v["variant_id"]) for v in (action["planned"] or {}).get("variants") or []]
        if not variants:
            continue
        done_day = action["done_at"].astimezone(zone).date()
        undone = action["undone_at"]
        last = yesterday if undone is None else undone.astimezone(zone).date() - timedelta(days=1)
        days = await days_of(conn, variants, done_day - timedelta(days=BASELINE_DAYS), last)
        impact = discount_impact(days, done_day, last)
        out[action["id"]] = impact_json(impact, done_day + timedelta(days=1), last)
    return out
