"""Handling a saved webhook event (S-1.4), in the worker.

A webhook only tells us *what* changed (an id). We read that object again from
the platform and save it with the same code as the full sync, so there is one
way data enters our tables. If this fails, the event keeps its error and the
hourly catch-up reads the change anyway.
"""

from datetime import UTC, datetime
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.crypto import TokenCipher
from app.db import store_session
from app.platforms.base import StorePlatform, WebhookEvent
from app.stores.service import access_token_for
from app.sync.save import save_order, save_product, save_raw, save_variant


async def handle_webhook_event(
    store_id: UUID,
    event_id: UUID,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime | None = None,
) -> str:
    """Apply one saved webhook event. Returns what was done (for the worker log)."""
    now = now or datetime.now(UTC)
    async with store_session(store_id, engine) as conn:
        row = (
            (
                await conn.execute(
                    text("""
                    SELECT e.topic, e.delivery_key, e.payload, e.processed_at,
                           s.platform_store_id, s.timezone
                    FROM raw.webhook_events e JOIN core.stores s ON s.id = e.store_id
                    WHERE e.id = :id
                """),
                    {"id": event_id},
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None or row["processed_at"] is not None:
        return "nothing to do"

    event = WebhookEvent(
        row["platform_store_id"], row["topic"], row["delivery_key"], row["payload"]
    )
    try:
        done = await apply_change(store_id, event, row["timezone"], engine, cipher, platform, now)
    except Exception as error:
        reason = f"{type(error).__name__}: {str(error).splitlines()[0] if str(error) else ''}"
        await mark(engine, store_id, event_id, error=reason[:300])
        raise
    await mark(engine, store_id, event_id)
    return done


async def apply_change(
    store_id: UUID,
    event: WebhookEvent,
    timezone: str,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime,
) -> str:
    change = platform.webhook_change(event)
    if change is None:
        return f"ignored topic {event.topic}"
    shop = event.platform_store_id

    if change.kind == "uninstalled":
        # The owner removed our app; its tokens no longer work. Reconnecting clears this.
        async with store_session(store_id, engine) as conn:
            await conn.execute(
                text("UPDATE core.stores SET disconnected_at = :now WHERE id = :id"),
                {"now": now, "id": store_id},
            )
        return "store disconnected"

    async def token() -> str:
        return await access_token_for(store_id, engine, cipher, platform)

    today = now.astimezone(ZoneInfo(timezone)).date()

    if change.kind == "order":
        found = await platform.order(shop, token, change.platform_id)
        if found is None:
            return "order no longer exists"
        raw, order = found
        async with store_session(store_id, engine) as conn:
            await save_raw(conn, store_id, [raw])
            await save_order(conn, store_id, order)
        return f"order {order.name} saved"

    if change.kind == "product":
        found = await platform.product(shop, token, change.platform_id)
        async with store_session(store_id, engine) as conn:
            if found is None:
                await conn.execute(
                    text("UPDATE core.products SET deleted_at = :now WHERE platform_id = :pid"),
                    {"now": now, "pid": change.platform_id},
                )
                return "product marked deleted"
            raw, product, variants = found
            await save_raw(conn, store_id, [raw, *(r for r, _ in variants)])
            await save_product(conn, store_id, product)
            for _, variant in variants:
                await save_variant(conn, store_id, variant, now, today)
        return f"product {product.title} saved"

    if change.kind == "stock":
        found = await platform.stock(shop, token, change.platform_id)
        if found is None:
            return "stock item has no variant"
        raw, variant = found
        async with store_session(store_id, engine) as conn:
            await save_raw(conn, store_id, [raw])
            saved = await save_variant(conn, store_id, variant, now, today)
        return "stock saved" if saved else "stock of an unknown product (next sync gets it)"

    return f"ignored change {change.kind}"


async def mark(engine: AsyncEngine, store_id: UUID, event_id: UUID, error: str | None = None):
    async with store_session(store_id, engine) as conn:
        await conn.execute(
            text("""
                UPDATE raw.webhook_events
                SET processed_at = CASE WHEN CAST(:error AS text) IS NULL THEN now() END,
                    error = :error  -- failed: stays unprocessed, with the reason
                WHERE id = :id
            """),
            {"id": event_id, "error": error},
        )
