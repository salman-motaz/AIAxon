"""Read what the reorder decisions need, for one store (inside its store session).

This file only reads rows; app/reorder/decisions.py (pure) decides. Per variant of an
ACTIVE product that is still in the store and whose stock the platform tracks:

  stock        core.stock_levels.available summed over the locations. A tracked
               variant with no stock row has an unknown stock: left out (never 0).
  daily rate   the mean of mart.forecasts.units for the 28 days from today
               (USE_MODEL is False, so this is the 28-day average). No forecast row
               -> None (unknown: no decision).
  history      mart.daily_sales before today, one entry per day from the variant's
               first row: units and "usable" (store open, could be bought; the same
               rule as the forecast, app/forecast/job.py). A day with no row is not
               usable. For the trend, the recent rate and the confidence.
  learned      mart.store_seasons: the store's own season per product (S-5.2).

"Today" is the store's local date at `now` (core.stores.timezone).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.forecast.job import UNAVAILABLE
from app.forecast.simple import HORIZON_DAYS
from app.seasons.learn import LearnedSeason
from app.seasons.load import SeasonTag, load_learned_seasons, load_season_tags
from app.settings.store_settings import StoreSettings, load_lead_times, load_settings


@dataclass(frozen=True)
class VariantStock:
    variant_id: UUID
    product_id: UUID
    stock: int
    daily_rate: Decimal | None  # None: no forecast
    units: tuple[int, ...]  # one per day, oldest first, the last is yesterday
    usable: tuple[bool, ...]


@dataclass(frozen=True)
class ReorderData:
    today: date
    settings: StoreSettings
    lead_times: dict[UUID, int]  # product -> its own lead time
    seasons: dict[UUID, SeasonTag]  # product -> its tag (confirmed or only suggested)
    variants: list[VariantStock]
    # product -> the store's own season (mart.store_seasons, S-5.2); used only when the
    # owner confirmed the product's season (app/reorder/decisions.py)
    learned: dict[UUID, LearnedSeason]


async def store_today(conn: AsyncConnection, now: datetime) -> date:
    zone = await conn.scalar(text("SELECT timezone FROM core.stores"))
    return now.astimezone(ZoneInfo(zone)).date()


async def load_reorder(conn: AsyncConnection, now: datetime) -> ReorderData:
    today = await store_today(conn, now)
    rows = (
        await conn.execute(
            text(
                "SELECT v.id, v.product_id, sum(s.available) AS stock"
                " FROM core.variants v"
                " JOIN core.products p ON p.id = v.product_id"
                " JOIN core.stock_levels s ON s.variant_id = v.id"
                " WHERE v.tracked AND p.status = 'ACTIVE' AND p.deleted_at IS NULL"
                " GROUP BY v.id, v.product_id ORDER BY v.product_id, v.id"
            )
        )
    ).all()

    rates = {
        row.variant_id: row.rate
        for row in await conn.execute(
            text(
                "SELECT variant_id, avg(units) AS rate FROM mart.forecasts"
                " WHERE day >= :today AND day < :end GROUP BY variant_id"
            ),
            {"today": today, "end": today + timedelta(days=HORIZON_DAYS)},
        )
    }

    days: dict[UUID, dict[date, tuple[int, bool]]] = {}
    for row in await conn.execute(
        text(
            "SELECT variant_id, day, units_sold, stock_status, store_closed"
            " FROM mart.daily_sales WHERE day < :today"
        ),
        {"today": today},
    ):
        usable = not row.store_closed and row.stock_status not in UNAVAILABLE
        days.setdefault(row.variant_id, {})[row.day] = (row.units_sold, usable)

    variants = []
    for row in rows:
        history = days.get(row.id, {})
        units, usable = [], []
        if history:
            day = min(history)
            while day < today:
                sold, ok = history.get(day, (0, False))
                units.append(sold)
                usable.append(ok)
                day += timedelta(days=1)
        rate = rates.get(row.id)
        variants.append(
            VariantStock(
                variant_id=row.id,
                product_id=row.product_id,
                stock=int(row.stock),
                daily_rate=None if rate is None else Decimal(rate),
                units=tuple(units),
                usable=tuple(usable),
            )
        )

    return ReorderData(
        today=today,
        settings=await load_settings(conn),
        lead_times=await load_lead_times(conn),
        seasons=await load_season_tags(conn),
        variants=variants,
        learned=await load_learned_seasons(conn),
    )
