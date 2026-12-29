"""Sales totals per month from our synced data, to compare with Shopify's own
report (S-1.3 Done-when). Run: make sales-report STORE=aiaxon-dev

In Shopify admin: Analytics -> Reports -> "Total sales over time", the same
dates, by month. Gross sales, discounts, returns, net sales, shipping, taxes
and total sales should match line by line.

Months are in the store's time zone, like Shopify's reports. Test orders are
left out (Shopify leaves them out too).
"""

import asyncio
import os
import sys
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

import psycopg
from sqlalchemy import text

from app.db import get_engine, store_session
from app.money.vat import VatRate, rate_on
from app.sales.currency import IN_STORE_CURRENCY
from app.sales.totals import LineAmounts, OrderAmounts, ReturnAmounts, SalesTotals, sales_totals

VAT_COUNTRY = "IL"  # the stores are in Israel (intent §3)


def find_store(name: str) -> UUID:
    """Store id from its address. Uses the owner connection: before a store is chosen,
    Row-Level Security shows no store to the app role. Development tool only."""
    address = name if "." in name else f"{name}.myshopify.com"
    with psycopg.connect(os.environ["ADMIN_DATABASE_URL"]) as conn:
        row = conn.execute(
            "SELECT id FROM core.stores WHERE platform_store_id = %s", (address,)
        ).fetchone()
    if not row:
        sys.exit(f"No connected store {address}. Connect it first (README: Connecting a store).")
    return row[0]


async def load(store_id: UUID):
    async with store_session(store_id, get_engine()) as conn:
        store = (
            (await conn.execute(text("SELECT name, timezone, currency FROM core.stores")))
            .mappings()
            .one()
        )
        since = await conn.scalar(
            text(
                "SELECT orders_since FROM core.sync_runs WHERE status = 'done'"
                " ORDER BY finished_at DESC LIMIT 1"
            )
        )
        if since is None:
            sys.exit("No finished sync yet. Run one: POST /stores/<id>/sync, then try again.")
        rates = [
            VatRate(row.valid_from, row.rate)
            for row in await conn.execute(
                text("SELECT valid_from, rate FROM core.vat_rates WHERE country = :c"),
                {"c": VAT_COUNTRY},
            )
        ]
        orders = (
            (
                await conn.execute(
                    text(f"""
                    SELECT id, processed_at, taxes_included, shipping, shipping_tax
                    FROM core.orders o
                    WHERE NOT is_test AND {IN_STORE_CURRENCY} AND processed_at >= :since
                """),
                    {"since": since},
                )
            )
            .mappings()
            .all()
        )
        lines = defaultdict(list)
        for row in await conn.execute(
            text("SELECT order_id, quantity, unit_price, discount, tax FROM core.order_lines")
        ):
            lines[row.order_id].append(
                LineAmounts(row.quantity, row.unit_price, row.discount, row.tax)
            )
        returns = (
            (
                await conn.execute(
                    text(f"""
                    SELECT r.refunded_at, r.quantity, r.subtotal, r.tax, o.taxes_included
                    FROM core.refund_lines r JOIN core.orders o ON o.id = r.order_id
                    WHERE NOT o.is_test AND {IN_STORE_CURRENCY}
                      AND r.refunded_at >= :since
                """),
                    {"since": since},
                )
            )
            .mappings()
            .all()
        )
    return store, since, rates, orders, lines, returns


def month_of(moment: datetime, zone: ZoneInfo) -> str:
    return moment.astimezone(zone).strftime("%Y-%m")


def report(store_id: UUID) -> None:
    store, since, rates, orders, lines, returns = asyncio.run(load(store_id))
    zone = ZoneInfo(store["timezone"])
    sales_by_month = defaultdict(list)
    for order in orders:
        local_day = order["processed_at"].astimezone(zone).date()
        sales_by_month[month_of(order["processed_at"], zone)].append(
            OrderAmounts(
                taxes_included=order["taxes_included"],
                vat_rate=rate_on(local_day, rates),
                lines=tuple(lines[order["id"]]),
                shipping=order["shipping"],
                shipping_tax=order["shipping_tax"],
            )
        )
    returns_by_month = defaultdict(list)
    for item in returns:
        returns_by_month[month_of(item["refunded_at"], zone)].append(
            ReturnAmounts(item["taxes_included"], item["quantity"], item["subtotal"], item["tax"])
        )

    first_day = since.astimezone(zone).date()
    today = datetime.now(UTC).astimezone(zone).date()
    print(f"{store['name']} ({store['currency']}), {first_day} .. {today}, time zone {zone.key}")
    print("Set the same dates in Shopify: Analytics -> Reports -> Total sales over time, by month.")
    print(f"(The first month starts on {first_day}, so it is only part of that month.)\n")

    columns = [
        "orders",
        "gross_sales",
        "discounts",
        "returns",
        "net_sales",
        "shipping",
        "taxes",
        "total_sales",
    ]
    print(f"{'month':<8}" + "".join(f"{c:>14}" for c in columns))
    months = sorted(set(sales_by_month) | set(returns_by_month))
    all_orders, all_returns = [], []
    for month in months:
        all_orders += sales_by_month[month]
        all_returns += returns_by_month[month]
        print_row(month, sales_totals(sales_by_month[month], returns_by_month[month]), columns)
    print_row("TOTAL", sales_totals(all_orders, all_returns), columns)


def print_row(label: str, totals: SalesTotals, columns: list[str]) -> None:
    cells = []
    for column in columns:
        value = getattr(totals, column)
        cells.append(f"{value:>14,.2f}" if isinstance(value, Decimal) else f"{value:>14}")
    print(f"{label:<8}" + "".join(cells))


if __name__ == "__main__":
    if len(sys.argv) != 2 or not sys.argv[1]:
        sys.exit("Usage: make sales-report STORE=aiaxon-dev")
    report(find_store(sys.argv[1]))
