"""The demand forecast of one store, as a background job (S-2.4, intent §9.1).

Each product gets either the model (S-2.3) or the simple 28-day average
(S-2.2). The rules below pick one, and the reason is saved next to every
number in mart.forecasts, so we can always say why a forecast looks the way it does.

forecast_store() is pure (no database, no clock). rebuild_forecasts() reads
mart.daily_sales, calls it, and replaces the store's rows in mart.forecasts.
Runs in the worker every night and after a store's first sync.
"""

import asyncio
import logging
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.forecast.model import closed_weekdays, train
from app.forecast.simple import HORIZON_DAYS, History, average_28

log = logging.getLogger("aiaxon.forecast")

# S-2.3: the model did not beat the 28-day average (59.7% vs 59.0% 4-week);
# False -> everything 28-day average, reason 'model_not_better'.
USE_MODEL = False
# 65 weeks; in S-2.3 the model was clearly worse in the two windows where it had only
# 13-14 months to learn from; fewer days -> 28-day average, reason 'little_store_history'.
# 455 was read off those same test windows, so it is not validated: check it on a separate
# validation period before USE_MODEL is switched on.
MIN_STORE_DAYS = 455
# Less than a week: even mean_7 is incomplete (not measured; young products < 91 days did
# better with the model in S-2.3); shorter -> 28-day average, reason 'little_product_history'.
MIN_PRODUCT_DAYS = 7

UNAVAILABLE = ("likely_out", "out_of_stock")  # stock statuses where the product could not be bought


@dataclass(frozen=True)
class ProductForecast:
    units: list[float]  # HORIZON_DAYS values
    method: str  # 'model' | 'average_28'
    reason: str | None  # why the average was used; None for the model


def _average(history: History, closed: set[int], origin: date) -> list[float]:
    """The 28-day average, with 0 on the weekdays the store does not open (like the model)."""
    # No usable day in the last 28 days gives 0 here, which means unknown, not zero demand.
    # Before type 1 (S-3.2) reads this: fall back to a longer period or mark it (needs a migration).
    units = average_28(history)
    for n in range(HORIZON_DAYS):
        if (origin + timedelta(days=n)).weekday() in closed:
            units[n] = 0.0
    return units


def forecast_store(
    histories: Mapping[str, History], origin: date, closed_days: Collection[date]
) -> dict[str, ProductForecast]:
    """Pick the method per product and forecast HORIZON_DAYS days. Pure.

    origin = the first day to forecast; every history ends the day before it.
    """
    closed = closed_weekdays(closed_days, origin - timedelta(days=1))

    def all_average(reason: str) -> dict[str, ProductForecast]:
        return {
            key: ProductForecast(_average(h, closed, origin), "average_28", reason)
            for key, h in histories.items()
        }

    store_days = max((len(h.units) for h in histories.values()), default=0)
    if store_days < MIN_STORE_DAYS:
        return all_average("little_store_history")
    if not USE_MODEL:
        return all_average("model_not_better")
    try:
        model = train(histories, origin, closed_days)
    except ValueError as error:  # no training row or no sale at all (or a scikit-learn input error)
        log.warning("forecast: model could not be trained, using the 28-day average: %s", error)
        return all_average("little_store_history")

    old = {key: h for key, h in histories.items() if len(h.units) >= MIN_PRODUCT_DAYS}
    predicted = model.forecast_many(old)
    result = {}
    for key, history in histories.items():
        if key in predicted:
            result[key] = ProductForecast(predicted[key], "model", None)
        else:
            units = _average(history, closed, origin)
            result[key] = ProductForecast(units, "average_28", "little_product_history")
    return result


async def rebuild_forecasts(store_id: UUID, engine: AsyncEngine) -> int:
    """Returns the number of rows written (0 if the store has no daily sales yet)."""
    async with store_session(store_id, engine) as conn:
        rows = (
            await conn.execute(
                text("""
                    SELECT variant_id, product_id, day, units_sold, stock_status, store_closed
                    FROM mart.daily_sales ORDER BY variant_id, day
                """)
            )
        ).all()
        if not rows:
            return 0

        # One History per variant; rows come oldest first, so appending keeps the order.
        units: dict[str, list[int]] = {}
        usable: dict[str, list[bool]] = {}
        product_of: dict[str, UUID] = {}
        for r in rows:
            key = str(r.variant_id)
            units.setdefault(key, []).append(r.units_sold)
            usable.setdefault(key, []).append(
                not r.store_closed and r.stock_status not in UNAVAILABLE
            )
            product_of[key] = r.product_id
        histories = {key: History(units[key], usable[key]) for key in units}
        origin = max(r.day for r in rows) + timedelta(days=1)
        closed_days = {r.day for r in rows if r.store_closed}

        # Training is CPU work: run it in a thread so the worker can still run other jobs.
        forecasts = await asyncio.to_thread(forecast_store, histories, origin, closed_days)

        new_rows = [
            {
                "store": store_id,
                "variant": UUID(key),
                "product": product_of[key],
                "made_on": origin,
                "day": origin + timedelta(days=n),
                "units": round(Decimal(value), 4),
                "method": forecast.method,
                "reason": forecast.reason,
            }
            for key, forecast in forecasts.items()
            for n, value in enumerate(forecast.units)
        ]
        await conn.execute(text("DELETE FROM mart.forecasts"))  # RLS: this store's rows only
        await conn.execute(
            text("""
                INSERT INTO mart.forecasts (store_id, variant_id, product_id, made_on, day,
                    units, method, reason)
                VALUES (:store, :variant, :product, :made_on, :day, :units, :method, :reason)
            """),
            new_rows,
        )
    return len(new_rows)
