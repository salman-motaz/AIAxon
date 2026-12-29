"""Learn one store's own seasons from its daily sales (S-5.2, intent §6 type 5).

Runs in the worker every night after the forecast (03:10 UTC, app/worker.py) and once
after the first forecast. Steps, in one store session (Row-Level Security):

1. Read mart.daily_sales of the last 24 full months, one entry per product and day:
   units = the units sold on its usable variant-days (store open, could be bought:
   app/forecast/job.py's rule), usable = at least one of its variants was usable that
   day. A product with several variants is one season (the season is the product's).
2. app/seasons/learn.py (pure) -> a season or None per product.
3. Replace the store's rows of mart.store_seasons (DELETE + INSERT, one transaction):
   a product that no longer has a clear season loses its row.

No LLM and no network: every number is code's.

Claude's call: the first sync queues this job next to the first reorder decisions
(they run at the same time). That is fine: a learned season is used only for products
whose season the OWNER confirmed, and right after the first sync none is confirmed yet.
"""

from collections import defaultdict
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.forecast.job import UNAVAILABLE
from app.reorder.load import store_today
from app.seasons.learn import WINDOW_MONTHS, add_months, learn_season, month_units


async def learn_store_seasons(store_id: UUID, engine: AsyncEngine, now: datetime) -> dict:
    """Rebuild mart.store_seasons for one store. Returns {"learned": rows written}."""
    async with store_session(store_id, engine) as conn:
        today = await store_today(conn, now)
        this_month = today.replace(day=1)
        days: dict[UUID, list[tuple[date, int, bool]]] = defaultdict(list)
        usable_sql = "NOT store_closed AND stock_status <> ALL(:unavailable)"
        for row in await conn.execute(
            text(
                "SELECT product_id, day,"
                f" coalesce(sum(units_sold) FILTER (WHERE {usable_sql}), 0) AS units,"
                f" bool_or({usable_sql}) AS usable"
                " FROM mart.daily_sales WHERE day >= :first AND day < :month"
                " GROUP BY product_id, day ORDER BY product_id, day"
            ),
            {
                "unavailable": list(UNAVAILABLE),
                "first": add_months(this_month, -WINDOW_MONTHS),
                "month": this_month,
            },
        ):
            days[row.product_id].append((row.day, int(row.units), row.usable))

        learned = {
            product: season
            for product, history in days.items()
            if (season := learn_season(month_units(history, today))) is not None
        }
        await conn.execute(text("DELETE FROM mart.store_seasons"))
        for product, season in learned.items():
            await conn.execute(
                text(
                    "INSERT INTO mart.store_seasons (store_id, product_id, season_start_month,"
                    " season_end_month, uplift, months_of_history, made_on)"
                    " VALUES (:store, :product, :start, :end, :uplift, :months, :today)"
                ),
                {
                    "store": store_id,
                    "product": product,
                    "start": season.start_month,
                    "end": season.end_month,
                    "uplift": season.uplift,
                    "months": season.months_of_history,
                    "today": today,
                },
            )
    return {"learned": len(learned)}
