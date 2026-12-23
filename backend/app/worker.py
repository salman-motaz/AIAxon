"""The background worker: runs jobs from the queue (see app/jobs.py).

Run with: arq app.worker.WorkerSettings  (the `worker` service in docker-compose.yml)

Jobs:
- sync_store_history: first full copy of a store (after it connects), then daily sales,
                      then queues its first forecast and profit decisions.
- handle_webhook:     apply one saved webhook event (seconds after the change).
- catch_up_store:     hourly safety net for one store: re-read what changed, then
                      rebuild its daily sales (mart.daily_sales).
- catch_up_all_stores (cron, every hour at :05): queue catch_up_store for each store.
- forecast_store:     rebuild one store's 28-day demand forecast (mart.forecasts).
                      Not after the hourly catch-up: once a night is enough, and
                      training the model is heavy work.
- forecast_all_stores (cron, every night at 02:30 UTC): queue forecast_store for each store.
- profit_decisions_store: create / refresh / remove one store's "sold at a loss" and
                      "thin margin" decisions (app/profit/decisions_job.py).
- profit_decisions_all_stores (cron, every night at 02:45 UTC, after the forecast):
                      queue profit_decisions_store for each store.

catch_up_store, forecast_store and profit_decisions_store are queued with a fixed job id
per store, so a second one is skipped while the first is waiting or running. ARQ also
refuses an id whose *result* is still kept (1 hour by default), which skipped every
second hourly catch-up.
Nothing reads job results (the log has the numbers), so WorkerSettings.keep_result = 0.
"""

import logging
from datetime import UTC, datetime
from uuid import UUID

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import text

from app.config import get_settings
from app.crypto import get_cipher
from app.db import get_engine, store_session
from app.forecast.job import rebuild_forecasts
from app.jobs import (
    CATCH_UP,
    FORECAST,
    HANDLE_WEBHOOK,
    PROFIT_DECISIONS,
    SYNC_HISTORY,
    queue_catch_up,
    queue_forecast,
    queue_profit_decisions,
)
from app.llm.provider import get_llm
from app.platforms import get_platforms
from app.platforms.base import StorePlatform
from app.profit.decisions_job import refresh_profit_decisions
from app.sales.daily_job import rebuild_daily_sales
from app.sync.runs import SyncAlreadyRunning, catch_up, sync_history
from app.sync.webhooks import handle_webhook_event

log = logging.getLogger("aiaxon.worker")


async def platform_of(store_id: UUID) -> StorePlatform | None:
    async with store_session(store_id, get_engine()) as conn:
        name = await conn.scalar(
            text("SELECT platform FROM core.stores WHERE id = :id"), {"id": store_id}
        )
    return get_platforms(get_settings())[name] if name else None


def webhook_url(platform: StorePlatform) -> str | None:
    """Where the platform should send webhooks; None in tests or without a tunnel."""
    return get_settings().public_url(f"/webhooks/{platform.name}")


async def sync_store_history(ctx: dict, store_id: str) -> dict:
    store = UUID(store_id)
    platform = await platform_of(store)
    if platform is None:
        log.warning("history sync: store %s not found", store)
        return {"skipped": "store_not_found"}
    cipher = get_cipher(get_settings())
    try:
        counts = await sync_history(
            store, get_engine(), cipher, platform, webhook_url=webhook_url(platform)
        )
    except SyncAlreadyRunning:
        log.info("history sync: store %s is already syncing", store)
        return {"skipped": "already_running"}
    counts["daily_sales_rows"] = await rebuild_daily_sales(store, get_engine())
    await queue_forecast(ctx["redis"], store)  # its own job: the forecast needs the daily sales
    await queue_profit_decisions(ctx["redis"], store)  # the first profit decisions, not tomorrow
    log.info("history sync: store %s done %s", store, counts)
    return counts


async def catch_up_store(ctx: dict, store_id: str) -> dict:
    store = UUID(store_id)
    platform = await platform_of(store)
    if platform is None:
        return {"skipped": "store_not_found"}
    cipher = get_cipher(get_settings())
    try:
        counts = await catch_up(
            store, get_engine(), cipher, platform, webhook_url=webhook_url(platform)
        )
    except SyncAlreadyRunning:
        return {"skipped": "already_running"}
    counts["daily_sales_rows"] = await rebuild_daily_sales(store, get_engine())
    log.info("catch-up: store %s done %s", store, counts)
    return counts


async def handle_webhook(ctx: dict, store_id: str, event_id: str) -> str:
    store = UUID(store_id)
    platform = await platform_of(store)
    if platform is None:
        return "store not found"
    cipher = get_cipher(get_settings())
    done = await handle_webhook_event(store, UUID(event_id), get_engine(), cipher, platform)
    log.info("webhook: store %s: %s", store, done)
    return done


async def catch_up_all_stores(ctx: dict) -> int:
    """Hourly: one catch-up job per connected store, so one failing store can't stop others."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_catch_up(ctx["redis"], store)
    return len(stores)


# The queued job around app.forecast.job.rebuild_forecasts (not its pure forecast_store).
async def forecast_store(ctx: dict, store_id: str) -> dict:
    rows = await rebuild_forecasts(UUID(store_id), get_engine())
    log.info("forecast: store %s done, %s rows", store_id, rows)
    return {"forecast_rows": rows}


async def forecast_all_stores(ctx: dict) -> int:
    """Nightly: one forecast job per connected store, after the day's sales are complete."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_forecast(ctx["redis"], store)
    return len(stores)


async def profit_decisions_store(ctx: dict, store_id: str) -> dict:
    llm = get_llm(get_settings())
    counts = await refresh_profit_decisions(UUID(store_id), get_engine(), llm, datetime.now(UTC))
    log.info("profit decisions: store %s done %s", store_id, counts)
    return counts


async def profit_decisions_all_stores(ctx: dict) -> int:
    """Nightly: one profit decisions job per connected store."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_profit_decisions(ctx["redis"], store)
    return len(stores)


JOBS = [sync_store_history, handle_webhook, catch_up_store, forecast_store, profit_decisions_store]
# The API and the cron jobs queue jobs by these names.
assert [f.__name__ for f in JOBS] == [
    SYNC_HISTORY,
    HANDLE_WEBHOOK,
    CATCH_UP,
    FORECAST,
    PROFIT_DECISIONS,
]


class WorkerSettings:
    functions = JOBS
    cron_jobs = [
        cron(catch_up_all_stores, minute=5),  # every hour at :05 (UTC)
        cron(forecast_all_stores, hour=2, minute=30),  # every night at 02:30 UTC
        # 15 minutes after the forecast. ARQ runs several jobs at once, so this only
        # lowers the chance that the two overlap; it does not need the forecast.
        cron(profit_decisions_all_stores, hour=2, minute=45),
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    job_timeout = 3 * 3600  # a big store's first sync can take a while
    # Job ids skip a job only while it waits or runs; no code reads results, and a kept
    # result would block the next hourly catch-up (also after a worker crash).
    keep_result = 0
    max_tries = 1  # failures are recorded (sync_runs / webhook_events); the catch-up retries
