"""Saving platform data into our tables. Every function works inside a
store-session transaction that the caller opened (Row-Level Security), and is
safe to repeat: rows are matched by the platform's id and updated.

Order matters: products before their variants, variants before the orders
that point at them.
"""

import json
import logging
from collections.abc import AsyncIterator, Iterable
from datetime import date, datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.save import set_cost
from app.platforms.base import OrderData, ProductData, RawRecord, VariantData

BATCH = 100  # objects per transaction

log = logging.getLogger("aiaxon.sync")


async def batches(items: AsyncIterator, size: int = BATCH) -> AsyncIterator[list]:
    batch = []
    async for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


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
                platform_updated_at = EXCLUDED.platform_updated_at, synced_at = now(),
                deleted_at = NULL  -- seen in the store again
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
    conn: AsyncConnection, store_id: UUID, variant: VariantData, now: datetime, day: date
) -> bool:
    """Save one variant with its price history, purchase cost, stock and today's stock snapshot.

    `day` is today in the store's time zone. False if the variant's product is unknown.
    """
    # The store's cost field as we saw it last time (None for a new variant), read
    # before the save below overwrites it.
    old_store_cost = await conn.scalar(
        text("SELECT store_cost FROM core.variants WHERE store_id = :store AND platform_id = :pid"),
        {"store": store_id, "pid": variant.platform_id},
    )
    variant_id = await conn.scalar(
        text("""
            INSERT INTO core.variants (store_id, product_id, platform_id, title, sku, price,
                compare_at_price, tracked, store_cost)
            SELECT :store, p.id, :pid, :title, :sku, :price, :compare_at, :tracked, :store_cost
            FROM core.products p WHERE p.store_id = :store AND p.platform_id = :product
            ON CONFLICT (store_id, platform_id) DO UPDATE SET
                product_id = EXCLUDED.product_id, title = EXCLUDED.title, sku = EXCLUDED.sku,
                price = EXCLUDED.price, compare_at_price = EXCLUDED.compare_at_price,
                tracked = EXCLUDED.tracked, synced_at = now(),
                -- An emptied cost field keeps the last value seen, so the same cost
                -- coming back later is not taken as a change.
                store_cost = COALESCE(EXCLUDED.store_cost, core.variants.store_cost)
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
            "store_cost": variant.cost,
        },
    )
    if variant_id is None:
        # Its product was added to the store after we read the products. The next sync gets it.
        return False

    # Purchase cost: only when the store's cost field really changed. So a cost the owner
    # typed in AIAxon stays until the store's own cost changes (latest change wins). An
    # emptied field changes nothing: we keep the last known cost, never erase or guess.
    if variant.cost is not None and variant.cost != old_store_cost:
        await set_cost(conn, store_id, variant_id, variant.cost, "store", None, now)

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

    # Today's stock snapshot: each change overwrites it, so the last one of the day stays.
    if variant.tracked:
        await conn.execute(
            text("""
                INSERT INTO core.stock_snapshots (store_id, variant_id, day, available, taken_at)
                VALUES (:store, :variant, :day, :available, :now)
                ON CONFLICT (variant_id, day) DO UPDATE
                SET available = EXCLUDED.available, taken_at = EXCLUDED.taken_at
                WHERE core.stock_snapshots.taken_at <= EXCLUDED.taken_at
            """),
            {
                "store": store_id,
                "variant": variant_id,
                "day": day,
                "available": sum(level.available for level in variant.stock),
                "now": now,
            },
        )
    return True


async def save_order(conn: AsyncConnection, store_id: UUID, order: OrderData) -> None:
    store_currency = await conn.scalar(text("SELECT currency FROM core.stores"))
    if order.currency != store_currency:
        # Saved, but in no money figure (app/sales/currency.py). No amounts in the log.
        log.warning(
            "order %s of store %s is in %s, the store is in %s: left out of every figure",
            order.name,
            store_id,
            order.currency,
            store_currency,
        )
    order_id = await conn.scalar(
        text("""
            INSERT INTO core.orders (store_id, platform_id, name, processed_at,
                platform_created_at, platform_updated_at, cancelled_at, currency,
                taxes_included, is_test, financial_status, subtotal, total_discounts, shipping,
                shipping_tax, total_tax, total_price, total_refunded, shipping_lines,
                payment_fees, shipping_refunded)
            VALUES (:store, :pid, :name, :processed, :created, :updated, :cancelled, :currency,
                :taxes_included, :is_test, :status, :subtotal, :discounts, :shipping,
                :shipping_tax, :tax, :total, :refunded, :shipping_lines, :fees, :shipping_refunded)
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
                -- Replaced, not kept: fees can become "not known" again (a later payment
                -- by another provider), and a stale number would be worse than none.
                shipping_lines = EXCLUDED.shipping_lines, payment_fees = EXCLUDED.payment_fees,
                shipping_refunded = EXCLUDED.shipping_refunded,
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
            "shipping_lines": order.shipping_lines,
            "fees": order.payment_fees,
            "shipping_refunded": order.shipping_refunded,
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
                    refund_platform_id, refunded_at, quantity, subtotal, tax, restocked)
                VALUES (:store, :order,
                    (SELECT id FROM core.order_lines
                     WHERE store_id = :store AND platform_id = :lpid),
                    :pid, :refund, :refunded_at, :quantity, :subtotal, :tax, :restocked)
                ON CONFLICT (store_id, platform_id) DO UPDATE SET
                    refunded_at = EXCLUDED.refunded_at, quantity = EXCLUDED.quantity,
                    subtotal = EXCLUDED.subtotal, tax = EXCLUDED.tax,
                    restocked = EXCLUDED.restocked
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
                "restocked": item.restocked,
            },
        )
