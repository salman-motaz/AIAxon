"""Load one store's profit per product for a period: the Profit screen
(app/profit/routes.py) and the profit decisions job (app/profit/decisions_job.py)
both call load_profit(), so the screen and the decisions always agree.

The period is the same as on the statistics screen (app/stats/routes.py): the last
N full days in the store's time zone, test orders left out.

This file only reads rows and hands them to the pure code: app/profit/profit.py
(the M-2.1 engine) for each line, app/profit/summary.py for the products, flags and
totals, app/profit/contribution.py for the full contribution margin (M-2.4). Call it
inside store_session(store_id): Row-Level Security then shows only that store's rows.

The contribution margin needs more than the simple profit: each order's shipping,
shipping lines and payment fees, the returns of the period's orders (whatever the
return date: returns count in the period of the sale), and the owner's delivery cost
history (app/costs/shipping.py). The profit decisions (M-2.3) still use the simple
profit only.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostPeriod, cost_on
from app.costs.shipping import shipping_cost_history, shipping_periods
from app.money.vat import VatRate, rate_on
from app.profit.contribution import (
    Contribution,
    ContributionLine,
    ContributionOrder,
    ContributionTotals,
    ReturnedItem,
    contribution_totals,
    product_contributions,
)
from app.profit.decisions import CostChange
from app.profit.profit import ProfitLine, ProfitOrder, order_profit
from app.profit.summary import (
    ProductProfit,
    ProfitTotals,
    SoldProfitLine,
    SourcedCost,
    product_profits,
    profit_totals,
)
from app.sales.currency import IN_STORE_CURRENCY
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
    # Full contribution margin (M-2.4): per product (by ProductProfit.key) and all together.
    contributions: dict[tuple, Contribution]
    contribution_totals: ContributionTotals
    # The owner's current delivery cost (cost, valid_from); None = not entered.
    shipping_cost: tuple[Decimal, datetime | None] | None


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
    returns = await load_returns_of_sales(conn, start, end)
    shipping_history = await shipping_cost_history(conn)
    delivery = shipping_periods(shipping_history)

    # The engine needs the cost periods only; the summary also needs their sources.
    periods = {variant: [row.period for row in history] for variant, history in costs.items()}
    sold = []
    contribution_orders = []
    for order in orders:
        its_lines = lines[order.id]
        profit_order = ProfitOrder(
            processed_at=order.processed_at,
            taxes_included=order.taxes_included,
            vat_rate=rate_on(order.processed_at.astimezone(zone).date(), rates),
            lines=tuple(line for _, line, _ in its_lines),
        )
        result = order_profit(profit_order, periods)
        # The engine returns the lines in the same order, so each meets its product again.
        contribution_lines = []
        for (product, _, line_id), line in zip(its_lines, result.lines, strict=True):
            sold.append(SoldProfitLine(product, order.processed_at, line))
            contribution_lines.append(ContributionLine(product, line, tuple(returns[line_id])))
        contribution_orders.append(
            ContributionOrder(
                taxes_included=order.taxes_included,
                shipping=order.shipping,
                shipping_tax=order.shipping_tax,
                shipping_lines=order.shipping_lines,
                payment_fees=order.payment_fees,
                # The delivery cost in force when the order was sold (None = not entered).
                delivery_cost=cost_on(order.processed_at, delivery),
                lines=tuple(contribution_lines),
                cancelled=order.cancelled_at is not None,
                shipping_refunded=order.shipping_refunded,
                total_refunded=order.total_refunded,
            )
        )

    rows = product_profits(sold, costs)
    contributions = product_contributions(contribution_orders)
    current = next((row for row in shipping_history if row.valid_to is None), None)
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
        contributions=contributions,
        contribution_totals=contribution_totals(contributions.values(), contribution_orders),
        shipping_cost=None if current is None else (current.cost, current.valid_from),
    )


async def load_sold_lines(conn: AsyncConnection, start: datetime, end: datetime):
    """Orders sold in [start, end) and their lines, each as (product, line, line id).

    Test orders are left out (as on the stats screen and in Shopify's reports).
    """
    period_filter = (
        f"NOT o.is_test AND {IN_STORE_CURRENCY}"
        " AND o.processed_at >= :start AND o.processed_at < :end"
    )
    params = {"start": start, "end": end}
    orders = (
        await conn.execute(
            text(
                "SELECT o.id, o.processed_at, o.taxes_included, o.shipping, o.shipping_tax,"
                " o.shipping_lines, o.payment_fees, o.shipping_refunded, o.total_refunded,"
                " o.cancelled_at"
                f" FROM core.orders o WHERE {period_filter}"
            ),
            params,
        )
    ).all()
    lines = defaultdict(list)
    for row in await conn.execute(
        text(
            "SELECT l.id, l.order_id, l.variant_id, l.quantity, l.unit_price, l.discount, l.tax,"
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
        lines[row.order_id].append((product, line, row.id))
    return orders, lines


async def load_returns_of_sales(conn: AsyncConnection, start: datetime, end: datetime):
    """Returns of the orders SOLD in [start, end), whatever the return date, by order line.

    "Of what I sold in this period, what came back" (M-2.4). A refund line without an
    order line (none in Shopify, but the column allows it) belongs to no product: left out.
    """
    returns = defaultdict(list)
    for row in await conn.execute(
        text(
            "SELECT r.order_line_id, r.quantity, r.subtotal, r.tax, r.restocked"
            " FROM core.refund_lines r JOIN core.orders o ON o.id = r.order_id"
            f" WHERE NOT o.is_test AND {IN_STORE_CURRENCY}"
            " AND o.processed_at >= :start AND o.processed_at < :end"
            " AND r.order_line_id IS NOT NULL"
            " ORDER BY r.refunded_at, r.platform_id"
        ),
        {"start": start, "end": end},
    ):
        item = ReturnedItem(row.quantity, row.subtotal, row.tax, row.restocked)
        returns[row.order_line_id].append(item)
    return returns


async def load_costs(conn: AsyncConnection) -> dict[UUID, list[SourcedCost]]:
    """Every variant's cost history, with each cost's source. RLS: this store's only."""
    costs = defaultdict(list)
    for row in await conn.execute(
        text("SELECT variant_id, cost, source, valid_from, valid_to FROM core.variant_costs")
    ):
        period_row = CostPeriod(row.cost, row.valid_from, row.valid_to)
        costs[row.variant_id].append(SourcedCost(period_row, row.source))
    return costs


async def load_cost_changes(conn: AsyncConnection) -> list[CostChange]:
    """Each variant's current cost beside the one before it (S-6.2), for ACTIVE
    products still in the store. A first cost has nothing before it: not listed.
    RLS: this store's only."""
    rows = await conn.execute(
        text(
            "SELECT v.product_id, v.id AS variant_id, v.price, c.cost AS new_cost,"
            " c.valid_from, before.cost AS old_cost"
            " FROM core.variant_costs c"
            " JOIN core.variants v ON v.id = c.variant_id"
            " JOIN core.products p ON p.id = v.product_id"
            " CROSS JOIN LATERAL (SELECT cost FROM core.variant_costs"
            "  WHERE variant_id = c.variant_id AND valid_to IS NOT NULL"
            "  ORDER BY valid_to DESC, valid_from DESC NULLS LAST, created_at DESC"
            "  LIMIT 1) before"
            " WHERE c.valid_to IS NULL AND c.valid_from IS NOT NULL"
            " AND p.status = 'ACTIVE' AND p.deleted_at IS NULL"
            " ORDER BY v.product_id, v.id"
        )
    )
    return [
        CostChange(r.product_id, r.variant_id, r.price, r.old_cost, r.new_cost, r.valid_from)
        for r in rows
    ]
