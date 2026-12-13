"""Syncing a store: the first full copy, and the hourly catch-up.

- history (S-1.3): on first connection, products, variants and the orders of
  the last 12 months (by sale date).
- catchup (S-1.4): every hour, products and variants again (prices, stock,
  today's stock snapshot) and every order created or changed since the last
  sync. Webhooks bring changes within seconds; the catch-up makes sure nothing
  is lost when a webhook fails or our server was down.

Both also make sure the store's webhooks are registered, and record the run in
core.sync_runs. Each batch is saved in one transaction in the store's session.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.crypto import TokenCipher
from app.db import store_session
from app.platforms.base import StorePlatform
from app.stores.service import access_token_for
from app.sync.save import batches, save_order, save_product, save_raw, save_variant

HISTORY_DAYS = 365  # intent §7: 12 months on first connection
CATCHUP_OVERLAP = timedelta(minutes=15)  # read a bit before the last sync, in case clocks differ
STALE_AFTER = timedelta(hours=3)  # a "running" sync older than this was cut off (crash)


class SyncAlreadyRunning(Exception):
    """Another sync of this store is still running."""


async def start_run(
    engine: AsyncEngine,
    store_id: UUID,
    orders_since: datetime,
    kind: str = "history",
    now: datetime | None = None,
) -> UUID:
    async with store_session(store_id, engine) as conn:
        # A sync that crashed stays "running" and would block every later one.
        await conn.execute(
            text("""
                UPDATE core.sync_runs
                SET status = 'failed', finished_at = now(), error = 'stopped without finishing'
                WHERE status = 'running' AND started_at < now() - make_interval(secs => :secs)
            """),
            {"secs": STALE_AFTER.total_seconds()},
        )
    try:
        async with store_session(store_id, engine) as conn:
            return await conn.scalar(
                text("""
                    INSERT INTO core.sync_runs (store_id, kind, orders_since, started_at)
                    VALUES (:store, :kind, :since, :now) RETURNING id
                """),
                {
                    "store": store_id,
                    "kind": kind,
                    "since": orders_since,
                    "now": now or datetime.now(UTC),
                },
            )
    except IntegrityError:
        raise SyncAlreadyRunning(str(store_id)) from None  # index sync_runs_one_running


async def finish_run(
    engine: AsyncEngine, store_id: UUID, run_id: UUID, counts: dict, error: str | None = None
) -> None:
    async with store_session(store_id, engine) as conn:
        await conn.execute(
            text("""
                UPDATE core.sync_runs
                SET status = :status, finished_at = now(), counts = CAST(:counts AS jsonb),
                    error = :error
                WHERE id = :id
            """),
            {
                "id": run_id,
                "status": "failed" if error else "done",
                "counts": json.dumps(counts),
                "error": error,
            },
        )


async def last_good_sync_start(engine: AsyncEngine, store_id: UUID) -> datetime | None:
    async with store_session(store_id, engine) as conn:
        return await conn.scalar(
            text("SELECT max(started_at) FROM core.sync_runs WHERE status = 'done'")
        )


async def sync_history(
    store_id: UUID,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime | None = None,
    webhook_url: str | None = None,
) -> dict[str, Any]:
    """First full copy: catalog + orders sold in the last 12 months."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=HISTORY_DAYS)
    return await _sync(store_id, engine, cipher, platform, now, "history", since, webhook_url)


async def catch_up(
    store_id: UUID,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime | None = None,
    webhook_url: str | None = None,
) -> dict[str, Any]:
    """Hourly: catalog + orders changed since the last good sync (a history sync if none)."""
    now = now or datetime.now(UTC)
    last = await last_good_sync_start(engine, store_id)
    if last is None:
        return await sync_history(store_id, engine, cipher, platform, now, webhook_url)
    since = last - CATCHUP_OVERLAP
    return await _sync(store_id, engine, cipher, platform, now, "catchup", since, webhook_url)


async def _sync(
    store_id: UUID,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime,
    kind: str,
    since: datetime,
    webhook_url: str | None,
) -> dict[str, Any]:
    # The next catch-up reads changes from this run's start, so record the sync's own time.
    run_id = await start_run(engine, store_id, since, kind, now)
    counts = {"products": 0, "variants": 0, "variants_skipped": 0, "orders": 0}

    async def token() -> str:
        return await access_token_for(store_id, engine, cipher, platform)

    try:
        async with store_session(store_id, engine) as conn:
            platform_store_id = await conn.scalar(
                text("SELECT platform_store_id FROM core.stores WHERE id = :id"), {"id": store_id}
            )
        if webhook_url:
            added = await platform.ensure_webhooks(platform_store_id, token, webhook_url)
            counts["webhooks_added"] = len(added)

        shop = await platform.shop(platform_store_id, token)
        async with store_session(store_id, engine) as conn:
            await conn.execute(
                text(
                    "UPDATE core.stores SET name = :n, currency = :c, timezone = :tz WHERE id = :id"
                ),
                {"n": shop.name, "c": shop.currency, "tz": shop.timezone, "id": store_id},
            )
        today = now.astimezone(ZoneInfo(shop.timezone)).date()  # the store's own day

        async for batch in batches(platform.products(platform_store_id, token)):
            async with store_session(store_id, engine) as conn:
                await save_raw(conn, store_id, (raw for raw, _ in batch))
                for _, product in batch:
                    await save_product(conn, store_id, product)
            counts["products"] += len(batch)

        async for batch in batches(platform.variants(platform_store_id, token)):
            async with store_session(store_id, engine) as conn:
                await save_raw(conn, store_id, (raw for raw, _ in batch))
                for _, variant in batch:
                    saved = await save_variant(conn, store_id, variant, now, today)
                    counts["variants" if saved else "variants_skipped"] += 1

        if kind == "history":
            orders = platform.orders(platform_store_id, token, since)
        else:
            orders = platform.orders_changed(platform_store_id, token, since)
        async for batch in batches(orders):
            async with store_session(store_id, engine) as conn:
                await save_raw(conn, store_id, (raw for raw, _ in batch))
                for _, order in batch:
                    await save_order(conn, store_id, order)
            counts["orders"] += len(batch)
    except Exception as error:
        # Short reason only: the type and first line. Never a token (none is in our errors).
        reason = f"{type(error).__name__}: {str(error).splitlines()[0] if str(error) else ''}"
        await finish_run(engine, store_id, run_id, counts, error=reason[:300])
        raise
    await finish_run(engine, store_id, run_id, counts)
    return counts
