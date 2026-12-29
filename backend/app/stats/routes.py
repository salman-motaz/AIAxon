"""The statistics screen (M-1.3): sales, sales per product and stock of one store.

GET /stores/{store_id}/stats?days=30

The period is "the last N days" in the store's time zone, ending yesterday
(today is not over yet). Shopify's "Last N days" presets are the same days, so
the owner can set the same dates in Shopify and compare.

Every number is computed by code: app/sales/totals.py for the sales totals and
app/stats/summary.py for the per-product rows (both pure, tested by hand).
This file only loads the rows and formats the answer. Money goes out as
decimal strings rounded to 0.01 ("1234.50"), never as floats.

Store data is read only inside store_session(store_id) (Row-Level Security),
after member_store_or_404 checked that the logged-in account is a member.
"""

from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from enum import IntEnum
from typing import Annotated
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import store_session
from app.money.vat import VatRate, money, rate_on
from app.sales.currency import IN_STORE_CURRENCY
from app.sales.daily_job import VAT_COUNTRY, history_start
from app.sales.totals import LineAmounts, OrderAmounts, ReturnAmounts, sales_totals
from app.stats.summary import (
    ProductInfo,
    ProductRef,
    ReturnedLine,
    SoldLine,
    VariantStock,
    product_counts,
    sold_products,
    stock_rows,
)
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["stats"])


def get_now() -> datetime:
    """The current time. A dependency, so tests can set the clock."""
    return datetime.now(UTC)


Now = Annotated[datetime, Depends(get_now)]


class Days(IntEnum):
    """The periods the screen offers, like Shopify's presets. Any other number -> 422.

    An IntEnum and not Literal[7, 30, 90, 365]: a query string arrives as text ("7"),
    which FastAPI turns into an enum member but not into a Literal number.
    """

    week = 7
    month = 30
    quarter = 90
    year = 365


def period(now: datetime, zone: ZoneInfo, days: int) -> tuple[date, date]:
    """(from, to) in store-local dates, both included: the last `days` full days."""
    to = now.astimezone(zone).date() - timedelta(days=1)
    return to - timedelta(days=days - 1), to


def local_midnight(day: date, zone: ZoneInfo) -> datetime:
    # 00:00 in the store's time zone; zoneinfo picks the right offset (summer time too).
    return datetime.combine(day, time(0), tzinfo=zone)


def utc_text(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).isoformat().replace("+00:00", "Z")


def money_text(value: Decimal) -> str:
    return str(money(value))


@router.get("/stores/{store_id}/stats")
async def store_stats(
    store_id: UUID,
    account_id: Account,
    engine: Engine,
    now: Now,
    days: Days = Days.month,
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:  # one transaction: one consistent view
        store = (
            (await conn.execute(text("SELECT currency, timezone FROM core.stores")))
            .mappings()
            .one()
        )
        zone = ZoneInfo(store["timezone"])
        first, last = period(now, zone, days)
        # Sales count in [from 00:00, to + 1 day 00:00) local time.
        start, end = local_midnight(first, zone), local_midnight(last + timedelta(days=1), zone)

        history_since, synced_at = await sync_times(conn)
        rates = await vat_rates(conn)
        orders, lines = await load_sales(conn, start, end)
        returns = await load_returns(conn, start, end)
        products, variants = await load_stock(conn)

    # Sales totals: every order and every returned unit of the period.
    order_amounts = []
    sold = []
    for order in orders:
        rate = rate_on(order.processed_at.astimezone(zone).date(), rates)
        its_lines = lines[order.id]
        order_amounts.append(
            OrderAmounts(
                taxes_included=order.taxes_included,
                vat_rate=rate,
                lines=tuple(amounts for _, amounts in its_lines),
                shipping=order.shipping,
                shipping_tax=order.shipping_tax,
            )
        )
        sold += [
            SoldLine(product, amounts, order.taxes_included, rate) for product, amounts in its_lines
        ]
    return_amounts = [item for _, item in returns]
    totals = sales_totals(order_amounts, return_amounts)

    # Per product: a returned unit with no order line (not linked to a product)
    # counts in the totals above only.
    returned = [ReturnedLine(product, item) for product, item in returns if product is not None]
    per_product = sold_products(sold, returned)
    stock = stock_rows(products, variants)
    counts = product_counts(stock)

    return {
        "currency": store["currency"],
        "timezone": store["timezone"],
        "from": first.isoformat(),
        "to": last.isoformat(),
        # Compare moments, not dates: the history starts mid-day, so its first local
        # day is only partly copied.
        "complete": history_since is not None and start >= history_since,
        "history_from": None
        if history_since is None
        else history_since.astimezone(zone).date().isoformat(),
        "synced_at": utc_text(synced_at),
        "sales": {
            "orders": totals.orders,
            "units_sold": totals.units_sold,
            "units_returned": totals.units_returned,
            "gross_sales": money_text(totals.gross_sales),
            "discounts": money_text(totals.discounts),
            "returns": money_text(totals.returns),
            "net_sales": money_text(totals.net_sales),
            "shipping": money_text(totals.shipping),
            "taxes": money_text(totals.taxes),
            "total_sales": money_text(totals.total_sales),
        },
        "sold_products": [
            {
                "product_id": None if row.product_id is None else str(row.product_id),
                "title": row.title,
                "deleted": row.deleted,
                "units_sold": row.units_sold,
                "units_returned": row.units_returned,
                "net_units": row.net_units,
                "gross_sales": money_text(row.gross_sales),
                "discounts": money_text(row.discounts),
                "returns": money_text(row.returns),
                "net_sales": money_text(row.net_sales),
            }
            for row in per_product
        ],
        "products": {
            "total": counts.total,
            "active": counts.active,
            "draft": counts.draft,
            "archived": counts.archived,
            "out_of_stock": counts.out_of_stock,
        },
        "stock": [
            {
                "product_id": str(row.product_id),
                "title": row.title,
                "status": row.status,
                "variants": row.variants,
                "tracked_variants": row.tracked_variants,
                "available": row.available,
                "out_of_stock_variants": row.out_of_stock_variants,
            }
            for row in stock
        ],
    }


async def sync_times(conn: AsyncConnection):
    """(start of the copied history, end of the last finished sync); None before the first.

    A demo store has no sync: its history starts at its first order (history_start)
    and synced_at stays None."""
    synced_at = await conn.scalar(
        text("SELECT max(finished_at) FROM core.sync_runs WHERE status = 'done'")
    )
    return await history_start(conn), synced_at


async def vat_rates(conn: AsyncConnection) -> list[VatRate]:
    rows = await conn.execute(
        text("SELECT valid_from, rate FROM core.vat_rates WHERE country = :c"),
        {"c": VAT_COUNTRY},
    )
    return [VatRate(row.valid_from, row.rate) for row in rows]


# Line -> product, for sales and returns alike. Through the line's variant; when the
# variant was deleted (variant_id NULL) through the platform's product id kept on the
# line, so a product still in the store never splits into two rows. Both ids are
# Shopify's GraphQL ids ("gid://shopify/Product/..."), see app/platforms/shopify_data.py.
PRODUCT_OF_LINE = (
    "LEFT JOIN core.variants v ON v.id = l.variant_id"
    " LEFT JOIN core.products p ON p.store_id = l.store_id AND"
    " (p.id = v.product_id OR (l.variant_id IS NULL AND p.platform_id = l.product_platform_id))"
)
# deleted: gone from the store (deleted_at set), or no product row at all.
PRODUCT_COLUMNS = (
    "p.id AS product_id, l.product_platform_id, COALESCE(p.title, l.title) AS title,"
    " (p.id IS NULL OR p.deleted_at IS NOT NULL) AS deleted"
)


async def load_sales(conn: AsyncConnection, start: datetime, end: datetime):
    """Orders sold in [start, end) and their lines, each line with its product.

    Test orders are left out (Shopify leaves them out of its reports too).
    """
    period_filter = (
        f"NOT o.is_test AND {IN_STORE_CURRENCY}"
        " AND o.processed_at >= :start AND o.processed_at < :end"
    )
    params = {"start": start, "end": end}
    orders = (
        await conn.execute(
            text(
                "SELECT o.id, o.processed_at, o.taxes_included, o.shipping, o.shipping_tax"
                f" FROM core.orders o WHERE {period_filter}"
            ),
            params,
        )
    ).all()
    # Only the lines of these orders, each with its product (PRODUCT_OF_LINE).
    lines = defaultdict(list)
    for row in await conn.execute(
        text(
            "SELECT l.order_id, l.quantity, l.unit_price, l.discount, l.tax,"
            f" {PRODUCT_COLUMNS}"
            " FROM core.order_lines l"
            " JOIN core.orders o ON o.id = l.order_id"
            f" {PRODUCT_OF_LINE}"
            f" WHERE {period_filter}"
            " ORDER BY l.order_id, l.platform_id"
        ),
        params,
    ):
        product = ProductRef(row.product_id, row.product_platform_id, row.title, row.deleted)
        amounts = LineAmounts(row.quantity, row.unit_price, row.discount, row.tax)
        lines[row.order_id].append((product, amounts))
    return orders, lines


async def load_returns(conn: AsyncConnection, start: datetime, end: datetime):
    """Returned units in [start, end), by the day of the return, not of the sale.

    Each comes with its product, or None when the refund line has no order line.
    """
    rows = await conn.execute(
        text(
            "SELECT r.quantity, r.subtotal, r.tax, o.taxes_included, r.order_line_id,"
            f" {PRODUCT_COLUMNS}"
            " FROM core.refund_lines r"
            " JOIN core.orders o ON o.id = r.order_id"
            " LEFT JOIN core.order_lines l ON l.id = r.order_line_id"
            f" {PRODUCT_OF_LINE}"
            f" WHERE NOT o.is_test AND {IN_STORE_CURRENCY}"
            " AND r.refunded_at >= :start AND r.refunded_at < :end"
            " ORDER BY r.refunded_at, r.platform_id"
        ),
        {"start": start, "end": end},
    )
    returns = []
    for row in rows:
        item = ReturnAmounts(row.taxes_included, row.quantity, row.subtotal, row.tax)
        product = (
            None
            if row.order_line_id is None
            else ProductRef(row.product_id, row.product_platform_id, row.title, row.deleted)
        )
        returns.append((product, item))
    return returns


async def load_stock(conn: AsyncConnection):
    """Products not deleted, and each of their variants with stock of all locations together."""
    products = [
        ProductInfo(row.id, row.title, row.status)
        for row in await conn.execute(
            text("SELECT id, title, status FROM core.products WHERE deleted_at IS NULL")
        )
    ]
    # A variant with no stock row yet counts as 0 available.
    variants = [
        VariantStock(row.product_id, row.tracked, row.available)
        for row in await conn.execute(
            text(
                "SELECT v.product_id, v.tracked, COALESCE(sum(s.available), 0) AS available"
                " FROM core.variants v"
                " JOIN core.products p ON p.id = v.product_id AND p.deleted_at IS NULL"
                " LEFT JOIN core.stock_levels s ON s.variant_id = v.id"
                " GROUP BY v.id"
            )
        )
    ]
    return products, variants
