"""The background worker: runs jobs from the queue (see app/jobs.py).

Run with: arq app.worker.WorkerSettings  (the `worker` service in docker-compose.yml)

Jobs:
- sync_store_history: first full copy of a store (after it connects), then daily sales.
- handle_webhook:     apply one saved webhook event (seconds after the change).
- catch_up_store:     hourly safety net for one store: re-read what changed, then
                      rebuild its daily sales (mart.daily_sales).
- catch_up_all_stores (cron, every hour at :05): queue catch_up_store for each store.
"""

import logging
from uuid import UUID

from arq import cron
from arq.connections import RedisSettings
from sqlalchemy import text

from app.config import get_settings
from app.crypto import get_cipher
from app.db import get_engine, store_session
from app.jobs import CATCH_UP, HANDLE_WEBHOOK, SYNC_HISTORY, queue_catch_up
from app.platforms import get_platforms
from app.platforms.base import StorePlatform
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


# The API queues jobs by these names.
assert [f.__name__ for f in (sync_store_history, handle_webhook, catch_up_store)] == [
    SYNC_HISTORY,
    HANDLE_WEBHOOK,
    CATCH_UP,
]


class WorkerSettings:
    functions = [sync_store_history, handle_webhook, catch_up_store]
    cron_jobs = [cron(catch_up_all_stores, minute=5)]  # every hour at :05 (UTC)
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    job_timeout = 3 * 3600  # a big store's first sync can take a while
    max_tries = 1  # failures are recorded (sync_runs / webhook_events); the catch-up retries
