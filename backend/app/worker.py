"""The background worker: runs jobs from the queue (see app/jobs.py).

Run with: arq app.worker.WorkerSettings  (the `worker` service in docker-compose.yml)

Jobs:
- sync_store_history: first full copy of a store (after it connects), then daily sales,
                      then queues its first forecast, profit decisions and season
                      suggestions; the forecast then queues the first reorder,
                      dead-stock and promote decisions (forecast_store,
                      then_decisions=True).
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
- suggest_seasons_store: the LLM suggests a season for each product without one
                      (app/seasons/job.py). Queued by the Seasons screen's button only
                      (the reorder job does it after the first sync and nightly).
- reorder_decisions_store: type 1, "order N units of this variant" (app/reorder/
                      decisions_job.py; it first suggests seasons still missing).
                      Right after, it emails the urgent ones once (app/alerts/job.py).
- reorder_decisions_all_stores (cron, every night at 02:50 UTC): one per store.
- dead_stock_decisions_store: type 3, a discount or a bundle for dead stock
                      (app/deadstock/decisions_job.py).
- dead_stock_decisions_all_stores (cron, every night at 02:55 UTC): one per store.
- promote_decisions_store: type 4, which product is worth promoting and why
                      (app/promote/decisions_job.py). Never runs an ad.
- promote_decisions_all_stores (cron, every night at 03:00 UTC): one per store.
- learn_seasons_store: type 5, each store's own seasons from >= 12 months of its daily
                      sales (app/seasons/learn_job.py, mart.store_seasons). Also queued
                      by the first forecast (then_decisions=True).
- learn_seasons_all_stores (cron, every night at 03:10 UTC, after the forecast): one
                      per store. The reorder job reads its rows the next night.
- ads_stats_store:    ads stage 1 (app/ads/job.py): copy the FAKE ad results into
                      core.ad_campaign_stats. Read-only; does nothing when
                      ADS_PROVIDER is empty (the default).
- ads_stats_all_stores (cron, every night at 03:20 UTC, ONLY when ADS_PROVIDER is
                      set): one per store.

Every job but sync_store_history and handle_webhook is
queued with a fixed job id per store, so a second one is skipped while the first is
waiting or running. ARQ also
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

from app.ads.job import copy_ad_stats
from app.ads.provider import get_ads
from app.alerts.job import send_urgent_alerts
from app.config import get_settings
from app.crypto import get_cipher
from app.db import get_engine, store_session
from app.deadstock.decisions_job import refresh_dead_stock_decisions
from app.email.outbox import get_email_sender
from app.forecast.job import rebuild_forecasts
from app.jobs import (
    ADS_STATS,
    CATCH_UP,
    DEAD_STOCK_DECISIONS,
    FORECAST,
    HANDLE_WEBHOOK,
    LEARN_SEASONS,
    PROFIT_DECISIONS,
    PROMOTE_DECISIONS,
    REORDER_DECISIONS,
    SUGGEST_SEASONS,
    SYNC_HISTORY,
    queue_ads_stats,
    queue_catch_up,
    queue_dead_stock_decisions,
    queue_forecast,
    queue_learn_seasons,
    queue_profit_decisions,
    queue_promote_decisions,
    queue_reorder_decisions,
)
from app.llm.provider import get_llm
from app.platforms import get_platforms, is_connectable
from app.platforms.base import StorePlatform
from app.profit.decisions_job import refresh_profit_decisions
from app.promote.decisions_job import refresh_promote_decisions
from app.reorder.decisions_job import refresh_reorder_decisions
from app.sales.daily_job import rebuild_daily_sales
from app.seasons.job import suggest_seasons
from app.seasons.learn_job import learn_store_seasons
from app.sync.runs import SyncAlreadyRunning, catch_up, sync_history
from app.sync.webhooks import handle_webhook_event

log = logging.getLogger("aiaxon.worker")


async def platform_of(store_id: UUID) -> StorePlatform | None:
    async with store_session(store_id, get_engine()) as conn:
        name = await conn.scalar(
            text("SELECT platform FROM core.stores WHERE id = :id"), {"id": store_id}
        )
    if not name:
        return None
    platform = get_platforms(get_settings())[name]
    # A demo store (FAKE) has no platform to sync from: its data is seeded locally.
    return platform if is_connectable(platform) else None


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
    # Its own job: the forecast needs the daily sales. When it is done it queues the
    # reorder and dead-stock decisions (they read the forecast; ARQ runs queued jobs at
    # the same time, so queuing them here would race it).
    await queue_forecast(ctx["redis"], store, then_decisions=True)
    await queue_profit_decisions(ctx["redis"], store)  # the first profit decisions, not tomorrow
    # No separate season job here (phase-3 review I-2): the reorder job, queued by the
    # forecast, suggests the missing seasons itself before the guard, so the LLM is
    # asked once per product, not by two jobs at the same time.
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
async def forecast_store(ctx: dict, store_id: str, then_decisions: bool = False) -> dict:
    rows = await rebuild_forecasts(UUID(store_id), get_engine())
    log.info("forecast: store %s done, %s rows", store_id, rows)
    if then_decisions:  # first sync: the decisions that read the forecast, now it exists
        await queue_reorder_decisions(ctx["redis"], UUID(store_id))
        await queue_dead_stock_decisions(ctx["redis"], UUID(store_id))
        await queue_promote_decisions(ctx["redis"], UUID(store_id))
        await queue_learn_seasons(ctx["redis"], UUID(store_id))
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


async def suggest_seasons_store(ctx: dict, store_id: str) -> dict:
    llm = get_llm(get_settings())
    counts = await suggest_seasons(UUID(store_id), get_engine(), llm, datetime.now(UTC))
    log.info("season suggestions: store %s done %s", store_id, counts)
    return counts


async def reorder_decisions_store(ctx: dict, store_id: str) -> dict:
    store, now = UUID(store_id), datetime.now(UTC)
    llm = get_llm(get_settings())
    counts = await refresh_reorder_decisions(store, get_engine(), llm, now)
    # The alerts are about the decisions just written, so right after them (S-3.5).
    sender = get_email_sender(get_settings(), store, get_engine())
    counts["alerts"] = await send_urgent_alerts(store, get_engine(), sender, now)
    log.info("reorder decisions: store %s done %s", store_id, counts)
    return counts


async def reorder_decisions_all_stores(ctx: dict) -> int:
    """Nightly: one reorder decisions job per connected store."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_reorder_decisions(ctx["redis"], store)
    return len(stores)


async def dead_stock_decisions_store(ctx: dict, store_id: str) -> dict:
    llm = get_llm(get_settings())
    counts = await refresh_dead_stock_decisions(
        UUID(store_id), get_engine(), llm, datetime.now(UTC)
    )
    log.info("dead stock decisions: store %s done %s", store_id, counts)
    return counts


async def dead_stock_decisions_all_stores(ctx: dict) -> int:
    """Nightly: one dead-stock decisions job per connected store."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_dead_stock_decisions(ctx["redis"], store)
    return len(stores)


async def promote_decisions_store(ctx: dict, store_id: str) -> dict:
    llm = get_llm(get_settings())
    counts = await refresh_promote_decisions(UUID(store_id), get_engine(), llm, datetime.now(UTC))
    log.info("promote decisions: store %s done %s", store_id, counts)
    return counts


async def promote_decisions_all_stores(ctx: dict) -> int:
    """Nightly: one promote decisions job per connected store."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_promote_decisions(ctx["redis"], store)
    return len(stores)


async def learn_seasons_store(ctx: dict, store_id: str) -> dict:
    counts = await learn_store_seasons(UUID(store_id), get_engine(), datetime.now(UTC))
    log.info("learned seasons: store %s done %s", store_id, counts)
    return counts


async def learn_seasons_all_stores(ctx: dict) -> int:
    """Nightly: one season-learning job per connected store, after the forecast."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_learn_seasons(ctx["redis"], store)
    return len(stores)


async def ads_stats_store(ctx: dict, store_id: str) -> dict:
    ads = get_ads(get_settings())
    if ads is None:  # switched off after the job was queued
        return {"skipped": "ads_off"}
    rows = await copy_ad_stats(UUID(store_id), get_engine(), ads, datetime.now(UTC))
    log.info("ad stats: store %s done, %s rows", store_id, rows)
    return {"ad_rows": rows}


async def ads_stats_all_stores(ctx: dict) -> int:
    """Nightly: one ad-stats job per connected store."""
    async with get_engine().connect() as conn:
        stores = (await conn.execute(text("SELECT core.connected_store_ids()"))).scalars().all()
    for store in stores:
        await queue_ads_stats(ctx["redis"], store)
    return len(stores)


JOBS = [
    sync_store_history,
    handle_webhook,
    catch_up_store,
    forecast_store,
    profit_decisions_store,
    suggest_seasons_store,
    reorder_decisions_store,
    dead_stock_decisions_store,
    promote_decisions_store,
    learn_seasons_store,
    ads_stats_store,
]
# The API and the cron jobs queue jobs by these names.
assert [f.__name__ for f in JOBS] == [
    SYNC_HISTORY,
    HANDLE_WEBHOOK,
    CATCH_UP,
    FORECAST,
    PROFIT_DECISIONS,
    SUGGEST_SEASONS,
    REORDER_DECISIONS,
    DEAD_STOCK_DECISIONS,
    PROMOTE_DECISIONS,
    LEARN_SEASONS,
    ADS_STATS,
]


def cron_jobs_for(ads_provider: str) -> list:
    """The nightly and hourly jobs. The ad stats only when ads are switched on."""
    jobs = [
        cron(catch_up_all_stores, minute=5),  # every hour at :05 (UTC)
        cron(forecast_all_stores, hour=2, minute=30),  # every night at 02:30 UTC
        # 15 minutes after the forecast. ARQ runs several jobs at once, so this only
        # lowers the chance that the two overlap; it does not need the forecast.
        cron(profit_decisions_all_stores, hour=2, minute=45),
        # Types 1 and 3 read the forecast: 20 and 25 minutes after it (same caveat).
        cron(reorder_decisions_all_stores, hour=2, minute=50),
        cron(dead_stock_decisions_all_stores, hour=2, minute=55),
        # Type 4 reads the forecast too, and comes after types 1-3 (same caveat).
        cron(promote_decisions_all_stores, hour=3, minute=0),
        # Type 5 reads the daily sales only; after the others so it never slows them.
        cron(learn_seasons_all_stores, hour=3, minute=10),
    ]
    if ads_provider:
        jobs.append(cron(ads_stats_all_stores, hour=3, minute=20))
    return jobs


class WorkerSettings:
    functions = JOBS
    cron_jobs = cron_jobs_for(get_settings().ads_provider)
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    job_timeout = 3 * 3600  # a big store's first sync can take a while
    # Job ids skip a job only while it waits or runs; no code reads results, and a kept
    # result would block the next hourly catch-up (also after a worker crash).
    keep_result = 0
    max_tries = 1  # failures are recorded (sync_runs / webhook_events); the catch-up retries
