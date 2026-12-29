"""Rebuild mart.daily_sales for one store from its synced data (S-2.1).

Loads orders, returns and stock snapshots, turns money into "without VAT" with
the same rules as the sales report (app/sales/totals.py), and lets the pure
code in app/sales/daily.py build the rows. The whole table of the store is
replaced in one transaction, so readers never see half of it.

Runs in the worker after every sync (first sync and hourly catch-up). A demo store
(platform 'demo', FAKE, `make seed-demo`) is never synced: its history is the orders
the seed script wrote, from the first one on (history_start below).
"""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.db import store_session
from app.money.vat import VatRate, rate_on
from app.sales.currency import IN_STORE_CURRENCY
from app.sales.daily import ReturnLine, SaleLine, VariantInfo, build_daily_sales
from app.sales.totals import LineAmounts, line_without_vat

VAT_COUNTRY = "IL"  # the stores are in Israel (intent §3)
DEMO_PLATFORM = "demo"  # app/platforms/demo.py


async def history_start(conn: AsyncConnection) -> datetime | None:
    """From when this store's orders are all copied; None before the first sync.

    A synced store: orders_since of its finished history sync. A demo store has no
    sync run (it has no platform to sync from), so without this its daily sales,
    statistics and profit would wait forever for a "first sync": its history starts
    at its first order instead. Call inside the store's session.
    """
    since = await conn.scalar(
        text(
            "SELECT min(orders_since) FROM core.sync_runs"
            " WHERE kind = 'history' AND status = 'done'"
        )
    )
    if since is None and await conn.scalar(text("SELECT platform FROM core.stores")) == (
        DEMO_PLATFORM
    ):
        since = await conn.scalar(text("SELECT min(processed_at) FROM core.orders"))
    return since


async def rebuild_daily_sales(
    store_id: UUID, engine: AsyncEngine, now: datetime | None = None
) -> int:
    """Returns the number of rows written (0 if the store has no finished first sync)."""
    now = now or datetime.now(UTC)
    async with store_session(store_id, engine) as conn:
        timezone = await conn.scalar(text("SELECT timezone FROM core.stores"))
        since = await history_start(conn)
        if timezone is None or since is None:
            return 0
        zone = ZoneInfo(timezone)

        def local_day(moment: datetime) -> date:
            return moment.astimezone(zone).date()

        first_day = local_day(since)
        last_day = local_day(now) - timedelta(days=1)  # only complete days

        rates = [
            VatRate(r.valid_from, r.rate)
            for r in await conn.execute(
                text("SELECT valid_from, rate FROM core.vat_rates WHERE country = :c"),
                {"c": VAT_COUNTRY},
            )
        ]

        sales = []
        for r in await conn.execute(
            text(f"""
                SELECT l.variant_id, o.id AS order_id, o.processed_at, o.taxes_included,
                       l.quantity, l.unit_price, l.discount, l.tax
                FROM core.order_lines l JOIN core.orders o ON o.id = l.order_id
                WHERE NOT o.is_test AND {IN_STORE_CURRENCY}
                  AND l.variant_id IS NOT NULL AND o.processed_at >= :start
            """),
            {"start": since},
        ):
            day = local_day(r.processed_at)
            line = LineAmounts(r.quantity, r.unit_price, r.discount, r.tax)
            gross, discount = line_without_vat(line, r.taxes_included, rate_on(day, rates))
            sales.append(SaleLine(r.variant_id, day, r.order_id, r.quantity, gross - discount))

        returns = [
            ReturnLine(
                r.variant_id,
                local_day(r.refunded_at),
                r.quantity,
                r.subtotal - (r.tax if r.taxes_included else 0),
            )
            for r in await conn.execute(
                text(f"""
                    SELECT l.variant_id, r.refunded_at, r.quantity, r.subtotal, r.tax,
                           o.taxes_included
                    FROM core.refund_lines r
                    JOIN core.order_lines l ON l.id = r.order_line_id
                    JOIN core.orders o ON o.id = r.order_id
                    WHERE NOT o.is_test AND {IN_STORE_CURRENCY}
                      AND l.variant_id IS NOT NULL
                """)
            )
        ]

        snapshots = {
            (r.variant_id, r.day): r.available
            for r in await conn.execute(
                text("SELECT variant_id, day, available FROM core.stock_snapshots")
            )
        }

        # A variant added to the store after the history starts begins on the day it
        # was added (or its first sale, if earlier: imported products can be newer
        # than their sales). Before that, its zeros would not be real days.
        first_sale = {}
        for sale in sales:
            first_sale[sale.variant_id] = min(first_sale.get(sale.variant_id, sale.day), sale.day)
        variants = []
        for r in await conn.execute(
            text("""
                SELECT v.id, v.product_id, p.platform_created_at
                FROM core.variants v JOIN core.products p ON p.id = v.product_id
            """)
        ):
            created = local_day(r.platform_created_at) if r.platform_created_at else None
            known = [d for d in (created, first_sale.get(r.id)) if d]
            starts = min(known) if known else None
            later = starts if starts and starts > first_day else None
            variants.append(VariantInfo(r.id, r.product_id, later))

        rows = build_daily_sales(variants, sales, returns, snapshots, first_day, last_day)

        await conn.execute(text("DELETE FROM mart.daily_sales"))  # RLS: this store's rows only
        if rows:
            await conn.execute(
                text("""
                    INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day,
                        units_sold, orders, net_sales, units_returned, returns_value, stock_end,
                        stock_status, store_closed)
                    VALUES (:store, :variant, :product, :day, :units, :orders, :net,
                        :returned, :returns_value, :stock, :status, :closed)
                """),
                [
                    {
                        "store": store_id,
                        "variant": row.variant_id,
                        "product": row.product_id,
                        "day": row.day,
                        "units": row.units_sold,
                        "orders": row.orders,
                        "net": row.net_sales,
                        "returned": row.units_returned,
                        "returns_value": row.returns_value,
                        "stock": row.stock_end,
                        "status": row.stock_status,
                        "closed": row.store_closed,
                    }
                    for row in rows
                ],
            )
    return len(rows)
