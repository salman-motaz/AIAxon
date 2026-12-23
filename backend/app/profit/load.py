"""Load one store's profit per product for a period: the Profit screen
(app/profit/routes.py) and the profit decisions job (app/profit/decisions_job.py)
both call load_profit(), so the screen and the decisions always agree.

The period is the same as on the statistics screen (app/stats/routes.py): the last
N full days in the store's time zone, test orders left out.

This file only reads rows and hands them to the pure code: app/profit/profit.py
(the M-2.1 engine) for each line, app/profit/summary.py for the products, flags and
totals. Call it inside store_session(store_id): Row-Level Security then shows only
that store's rows.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostPeriod
from app.money.vat import VatRate, rate_on
from app.profit.profit import ProfitLine, ProfitOrder, order_profit
from app.profit.summary import (
    ProductProfit,
    ProfitTotals,
    SoldProfitLine,
    SourcedCost,
    product_profits,
    profit_totals,
)
from app.stats.routes import (
    PRODUCT_COLUMNS,
    PRODUCT_OF_LINE,
    local_midnight,
    period,
    sync_times,
    vat_rates,
)
from app.stats.summary import ProductRef


@dataclass(frozen=True)
class ProfitData:
    currency: str
    timezone: str
    first: date  # first day of the period (store-local), included
    last: date  # last day of the period (store-local), included
    start: datetime  # first: 00:00 local time, as a moment
    history_since: datetime | None  # start of the copied history; None before the first sync
    synced_at: datetime | None  # end of the last finished sync
    rates: list[VatRate]  # every VAT rate known (the screen shows those in the period)
    rows: list[ProductProfit]  # one per product sold, worst flag first
    totals: ProfitTotals


async def load_profit(conn: AsyncConnection, now: datetime, days: int) -> ProfitData:
    """Profit per product of the last `days` full days before `now`. One transaction
    (the caller's), so every number comes from one consistent view of the data."""
    store = (
        (await conn.execute(text("SELECT currency, timezone FROM core.stores"))).mappings().one()
    )
    zone = ZoneInfo(store["timezone"])
    first, last = period(now, zone, days)
    # Sales count in [from 00:00, to + 1 day 00:00) local time, like the stats screen.
    start, end = local_midnight(first, zone), local_midnight(last + timedelta(days=1), zone)

    history_since, synced_at = await sync_times(conn)
    rates = await vat_rates(conn)
    orders, lines = await load_sold_lines(conn, start, end)
    costs = await load_costs(conn)

    # The engine needs the cost periods only; the summary also needs their sources.
    periods = {variant: [row.period for row in history] for variant, history in costs.items()}
    sold = []
    for order in orders:
        its_lines = lines[order.id]
        profit_order = ProfitOrder(
            processed_at=order.processed_at,
            taxes_included=order.taxes_included,
            vat_rate=rate_on(order.processed_at.astimezone(zone).date(), rates),
            lines=tuple(line for _, line in its_lines),
        )
        result = order_profit(profit_order, periods)
        # The engine returns the lines in the same order, so each meets its product again.
        for (product, _), line in zip(its_lines, result.lines, strict=True):
            sold.append(SoldProfitLine(product, order.processed_at, line))

    rows = product_profits(sold, costs)
    return ProfitData(
        currency=store["currency"],
        timezone=store["timezone"],
        first=first,
        last=last,
        start=start,
        history_since=history_since,
        synced_at=synced_at,
        rates=rates,
        rows=rows,
        totals=profit_totals(rows),
    )


async def load_sold_lines(conn: AsyncConnection, start: datetime, end: datetime):
    """Orders sold in [start, end) and their lines, each line with its product.

    Test orders are left out (as on the stats screen and in Shopify's reports).
    """
    period_filter = "NOT o.is_test AND o.processed_at >= :start AND o.processed_at < :end"
    params = {"start": start, "end": end}
    orders = (
        await conn.execute(
            text(
                "SELECT o.id, o.processed_at, o.taxes_included"
                f" FROM core.orders o WHERE {period_filter}"
            ),
            params,
        )
    ).all()
    lines = defaultdict(list)
    for row in await conn.execute(
        text(
            "SELECT l.order_id, l.variant_id, l.quantity, l.unit_price, l.discount, l.tax,"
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
        line = ProfitLine(row.variant_id, row.quantity, row.unit_price, row.discount, row.tax)
        lines[row.order_id].append((product, line))
    return orders, lines


async def load_costs(conn: AsyncConnection) -> dict[UUID, list[SourcedCost]]:
    """Every variant's cost history, with each cost's source. RLS: this store's only."""
    costs = defaultdict(list)
    for row in await conn.execute(
        text("SELECT variant_id, cost, source, valid_from, valid_to FROM core.variant_costs")
    ):
        period_row = CostPeriod(row.cost, row.valid_from, row.valid_to)
        costs[row.variant_id].append(SourcedCost(period_row, row.source))
    return costs
