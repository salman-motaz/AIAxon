"""History sync: copy a store's last 12 months from its platform (S-1.3).

Order of work: shop details -> products -> variants (with price and stock) ->
orders (with lines and returns). Each object is saved raw first, then in the
cleaned tables, in batches; each batch is one transaction inside the store's
own session (Row-Level Security).

Safe to run again: every row is matched by the platform's id and updated, so
a second run never makes duplicates.
"""

import json
from collections.abc import AsyncIterator, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.crypto import TokenCipher
from app.db import store_session
from app.platforms.base import (
    OrderData,
    ProductData,
    RawRecord,
    StorePlatform,
    VariantData,
)
from app.stores.service import access_token_for

HISTORY_DAYS = 365  # intent §7: 12 months on first connection
BATCH = 100  # objects per transaction
STALE_AFTER = timedelta(hours=3)  # a "running" sync older than this was cut off (crash)


class SyncAlreadyRunning(Exception):
    """Another sync of this store is still running."""


async def start_run(engine: AsyncEngine, store_id: UUID, orders_since: datetime) -> UUID:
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
                    INSERT INTO core.sync_runs (store_id, kind, orders_since)
                    VALUES (:store, 'history', :since) RETURNING id
                """),
                {"store": store_id, "since": orders_since},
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


async def batches(items: AsyncIterator, size: int = BATCH) -> AsyncIterator[list]:
    batch = []
    async for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


# ---- Saving (one batch, inside one store-session transaction) -----------------


async def save_raw(conn: AsyncConnection, store_id: UUID, records: Iterable[RawRecord]) -> None:
    for record in records:
        await conn.execute(
            text("""
                INSERT INTO raw.platform_records (store_id, kind, platform_id, payload)
                VALUES (:store, :kind, :pid, CAST(:payload AS jsonb))
                ON CONFLICT (store_id, kind, platform_id) DO UPDATE
                SET payload = EXCLUDED.payload, received_at = now()
            """),
            {
                "store": store_id,
                "kind": record.kind,
                "pid": record.platform_id,
                "payload": json.dumps(record.payload, ensure_ascii=False),
            },
        )


async def save_product(conn: AsyncConnection, store_id: UUID, product: ProductData) -> None:
    await conn.execute(
        text("""
            INSERT INTO core.products (store_id, platform_id, title, product_type, vendor,
                status, tags, platform_created_at, platform_updated_at)
            VALUES (:store, :pid, :title, :type, :vendor, :status, :tags, :created, :updated)
            ON CONFLICT (store_id, platform_id) DO UPDATE SET
                title = EXCLUDED.title, product_type = EXCLUDED.product_type,
                vendor = EXCLUDED.vendor, status = EXCLUDED.status, tags = EXCLUDED.tags,
                platform_created_at = EXCLUDED.platform_created_at,
                platform_updated_at = EXCLUDED.platform_updated_at, synced_at = now()
        """),
        {
            "store": store_id,
            "pid": product.platform_id,
            "title": product.title,
            "type": product.product_type,
            "vendor": product.vendor,
            "status": product.status,
            "tags": list(product.tags),
            "created": product.created_at,
            "updated": product.updated_at,
        },
    )


async def save_variant(
    conn: AsyncConnection, store_id: UUID, variant: VariantData, now: datetime
) -> bool:
    """Save one variant with its price history and stock. False if its product is unknown."""
    variant_id = await conn.scalar(
        text("""
            INSERT INTO core.variants (store_id, product_id, platform_id, title, sku, price,
                compare_at_price, tracked)
            SELECT :store, p.id, :pid, :title, :sku, :price, :compare_at, :tracked
            FROM core.products p WHERE p.store_id = :store AND p.platform_id = :product
            ON CONFLICT (store_id, platform_id) DO UPDATE SET
                product_id = EXCLUDED.product_id, title = EXCLUDED.title, sku = EXCLUDED.sku,
                price = EXCLUDED.price, compare_at_price = EXCLUDED.compare_at_price,
                tracked = EXCLUDED.tracked, synced_at = now()
            RETURNING id
        """),
        {
            "store": store_id,
            "product": variant.product_platform_id,
            "pid": variant.platform_id,
            "title": variant.title,
            "sku": variant.sku,
            "price": variant.price,
            "compare_at": variant.compare_at_price,
            "tracked": variant.tracked,
        },
    )
    if variant_id is None:
        # Its product was added to the store after we read the products. The next sync gets it.
        return False

    # Price history: close the current price if it changed, then open the new one.
    price = {"store": store_id, "variant": variant_id, "now": now}
    price |= {"price": variant.price, "compare_at": variant.compare_at_price}
    await conn.execute(
        text("""
            UPDATE core.variant_prices SET valid_to = :now
            WHERE variant_id = :variant AND valid_to IS NULL
              AND (price <> :price OR compare_at_price IS DISTINCT FROM :compare_at)
        """),
        price,
    )
    await conn.execute(
        text("""
            INSERT INTO core.variant_prices (store_id, variant_id, price, compare_at_price,
                valid_from)
            SELECT :store, :variant, :price, :compare_at, :now
            WHERE NOT EXISTS (SELECT 1 FROM core.variant_prices
                              WHERE variant_id = :variant AND valid_to IS NULL)
        """),
        price,
    )

    # Stock now, per location; a location that no longer stocks it is removed.
    for level in variant.stock:
        await conn.execute(
            text("""
                INSERT INTO core.stock_levels (store_id, variant_id, location_platform_id,
                    location_name, available, on_hand)
                VALUES (:store, :variant, :loc, :loc_name, :available, :on_hand)
                ON CONFLICT (variant_id, location_platform_id) DO UPDATE SET
                    location_name = EXCLUDED.location_name, available = EXCLUDED.available,
                    on_hand = EXCLUDED.on_hand, synced_at = now()
            """),
            {
                "store": store_id,
                "variant": variant_id,
                "loc": level.location_platform_id,
                "loc_name": level.location_name,
                "available": level.available,
                "on_hand": level.on_hand,
            },
        )
    await conn.execute(
        text("""
            DELETE FROM core.stock_levels
            WHERE variant_id = :variant AND NOT (location_platform_id = ANY(:locs))
        """),
        {"variant": variant_id, "locs": [s.location_platform_id for s in variant.stock]},
    )
    return True


async def save_order(conn: AsyncConnection, store_id: UUID, order: OrderData) -> None:
    order_id = await conn.scalar(
        text("""
            INSERT INTO core.orders (store_id, platform_id, name, processed_at,
                platform_created_at, platform_updated_at, cancelled_at, currency,
                taxes_included, is_test, financial_status, subtotal, total_discounts, shipping,
                shipping_tax, total_tax, total_price, total_refunded)
            VALUES (:store, :pid, :name, :processed, :created, :updated, :cancelled, :currency,
                :taxes_included, :is_test, :status, :subtotal, :discounts, :shipping,
                :shipping_tax, :tax, :total, :refunded)
            ON CONFLICT (store_id, platform_id) DO UPDATE SET
                name = EXCLUDED.name, processed_at = EXCLUDED.processed_at,
                platform_created_at = EXCLUDED.platform_created_at,
                platform_updated_at = EXCLUDED.platform_updated_at,
                cancelled_at = EXCLUDED.cancelled_at, currency = EXCLUDED.currency,
                taxes_included = EXCLUDED.taxes_included, is_test = EXCLUDED.is_test,
                financial_status = EXCLUDED.financial_status, subtotal = EXCLUDED.subtotal,
                total_discounts = EXCLUDED.total_discounts, shipping = EXCLUDED.shipping,
                shipping_tax = EXCLUDED.shipping_tax, total_tax = EXCLUDED.total_tax,
                total_price = EXCLUDED.total_price, total_refunded = EXCLUDED.total_refunded,
                synced_at = now()
            RETURNING id
        """),
        {
            "store": store_id,
            "pid": order.platform_id,
            "name": order.name,
            "processed": order.processed_at,
            "created": order.created_at,
            "updated": order.updated_at,
            "cancelled": order.cancelled_at,
            "currency": order.currency,
            "taxes_included": order.taxes_included,
            "is_test": order.is_test,
            "status": order.financial_status,
            "subtotal": order.subtotal,
            "discounts": order.total_discounts,
            "shipping": order.shipping,
            "shipping_tax": order.shipping_tax,
            "tax": order.total_tax,
            "total": order.total_price,
            "refunded": order.total_refunded,
        },
    )

    for line in order.lines:
        await conn.execute(
            text("""
                INSERT INTO core.order_lines (store_id, order_id, platform_id, variant_id,
                    variant_platform_id, product_platform_id, title, sku, quantity, unit_price,
                    discount, tax)
                VALUES (:store, :order, :pid,
                    (SELECT id FROM core.variants WHERE store_id = :store AND platform_id = :vpid),
                    :vpid, :ppid, :title, :sku, :quantity, :unit_price, :discount, :tax)
                ON CONFLICT (store_id, platform_id) DO UPDATE SET
                    variant_id = EXCLUDED.variant_id, title = EXCLUDED.title, sku = EXCLUDED.sku,
                    quantity = EXCLUDED.quantity, unit_price = EXCLUDED.unit_price,
                    discount = EXCLUDED.discount, tax = EXCLUDED.tax
            """),
            {
                "store": store_id,
                "order": order_id,
                "pid": line.platform_id,
                "vpid": line.variant_platform_id,
                "ppid": line.product_platform_id,
                "title": line.title,
                "sku": line.sku,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "discount": line.discount,
                "tax": line.tax,
            },
        )

    for item in order.refund_lines:
        await conn.execute(
            text("""
                INSERT INTO core.refund_lines (store_id, order_id, order_line_id, platform_id,
                    refund_platform_id, refunded_at, quantity, subtotal, tax)
                VALUES (:store, :order,
                    (SELECT id FROM core.order_lines
                     WHERE store_id = :store AND platform_id = :lpid),
                    :pid, :refund, :refunded_at, :quantity, :subtotal, :tax)
                ON CONFLICT (store_id, platform_id) DO UPDATE SET
                    refunded_at = EXCLUDED.refunded_at, quantity = EXCLUDED.quantity,
                    subtotal = EXCLUDED.subtotal, tax = EXCLUDED.tax
            """),
            {
                "store": store_id,
                "order": order_id,
                "lpid": item.line_platform_id,
                "pid": item.platform_id,
                "refund": item.refund_platform_id,
                "refunded_at": item.refunded_at,
                "quantity": item.quantity,
                "subtotal": item.subtotal,
                "tax": item.tax,
            },
        )


# ---- The whole sync -------------------------------------------------------------


async def sync_history(
    store_id: UUID,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Copy the store's products, variants, stock and last 12 months of orders.

    Returns the counts. Raises SyncAlreadyRunning if another sync of the store runs.
    """
    now = now or datetime.now(UTC)
    since = now - timedelta(days=HISTORY_DAYS)
    run_id = await start_run(engine, store_id, since)
    counts = {"products": 0, "variants": 0, "variants_skipped": 0, "orders": 0}

    async def token() -> str:
        return await access_token_for(store_id, engine, cipher, platform)

    try:
        async with store_session(store_id, engine) as conn:
            platform_store_id = await conn.scalar(
                text("SELECT platform_store_id FROM core.stores WHERE id = :id"), {"id": store_id}
            )
        shop = await platform.shop(platform_store_id, token)
        async with store_session(store_id, engine) as conn:
            await conn.execute(
                text(
                    "UPDATE core.stores SET name = :n, currency = :c, timezone = :tz WHERE id = :id"
                ),
                {"n": shop.name, "c": shop.currency, "tz": shop.timezone, "id": store_id},
            )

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
                    saved = await save_variant(conn, store_id, variant, now)
                    counts["variants" if saved else "variants_skipped"] += 1

        async for batch in batches(platform.orders(platform_store_id, token, since)):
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
