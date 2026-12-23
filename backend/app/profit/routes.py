"""The profit screen (M-2.2): profit per product, with loss and thin-margin flags.

GET /stores/{store_id}/profit?days=30

The period is the same as on the statistics screen (app/stats/routes.py): the last
N full days in the store's time zone, test orders left out.

Every number is computed by code: app/profit/profit.py (the M-2.1 engine) gives
each line's revenue, cost and profit, and app/profit/summary.py adds them up per
product and sets the flags (both pure, tested by hand). This file only loads the
rows and formats the answer. Each number comes with its source: the costs' sources
('store' / 'manual' / 'csv') per product, and the VAT rates of the period.

Profit here = price paid without VAT, after discounts − purchase cost. Returns,
shipping and fees are NOT in it (full contribution margin, M-2.4).

Money goes out as decimal strings rounded to 0.01 ("14.15") and margins as percent
strings with one decimal ("14.3"), never as floats. Rounding is only for showing:
the flags are decided on the exact numbers.

Store data is read only inside store_session(store_id) (Row-Level Security),
after member_store_or_404 checked that the logged-in account is a member.
"""

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostPeriod
from app.db import store_session
from app.money.vat import money, rate_on
from app.profit.profit import ProfitLine, ProfitOrder, order_profit
from app.profit.summary import (
    THIN_MARGIN,
    SoldProfitLine,
    SourcedCost,
    product_profits,
    profit_totals,
    rates_in_period,
)
from app.stats.routes import (
    PRODUCT_COLUMNS,
    PRODUCT_OF_LINE,
    Days,
    Now,
    local_midnight,
    money_text,
    period,
    sync_times,
    utc_text,
    vat_rates,
)
from app.stats.summary import ProductRef
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["profit"])


def percent_text(rate: Decimal) -> str:
    """A rate as a plain percent: 0.18 -> "18", 0.10 -> "10", 0.075 -> "7.5"."""
    # normalize() drops trailing zeros (18.00 -> 18); :f never writes "1E+1".
    return f"{(rate * 100).normalize():f}"


def margin_text(margin: Decimal | None) -> str | None:
    """A margin as a percent with one decimal: 0.14271 -> "14.3". Display only."""
    if margin is None:
        return None
    shown = (margin * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    # A tiny loss rounds to "-0.0": show "0.0" (the flag still says "loss").
    return str(abs(shown) if shown == 0 else shown)


def money_or_none(value: Decimal | None) -> str | None:
    # None = no cost known: the screen says "cost missing", never shows 0.
    if value is None:
        return None
    shown = money(value)
    return str(abs(shown) if shown == 0 else shown)  # never "-0.00"


@router.get("/stores/{store_id}/profit")
async def store_profit(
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
    totals = profit_totals(rows)

    return {
        "currency": store["currency"],
        "timezone": store["timezone"],
        "from": first.isoformat(),
        "to": last.isoformat(),
        # As on the stats screen: compare moments, the history starts mid-day.
        "complete": history_since is not None and start >= history_since,
        "history_from": None
        if history_since is None
        else history_since.astimezone(zone).date().isoformat(),
        "synced_at": utc_text(synced_at),
        "thin_margin": percent_text(THIN_MARGIN),  # so the screen can say "under 10%"
        # The source of "without VAT": the rates in force in the period.
        "vat": [
            {"valid_from": rate.valid_from.isoformat(), "rate": percent_text(rate.rate)}
            for rate in rates_in_period(first, last, rates)
        ],
        "totals": {
            "revenue": money_text(totals.revenue),
            "cost": money_or_none(totals.cost),
            "profit": money_or_none(totals.profit),
            "margin": margin_text(totals.margin),
            "flag": totals.flag,
            "products": totals.products,
            "products_without_cost": totals.products_without_cost,
            "products_needing_cost": totals.products_needing_cost,
        },
        "products": [
            {
                "product_id": None if row.product_id is None else str(row.product_id),
                "title": row.title,
                "deleted": row.deleted,
                "units": row.units,
                "revenue": money_text(row.revenue),
                "cost": money_or_none(row.cost),
                "profit": money_or_none(row.profit),
                "margin": margin_text(row.margin),
                "flag": row.flag,
                "units_without_cost": row.units_without_cost,
                "cost_sources": list(row.cost_sources),
                # The variants to ask a cost for: the screen links them to the Costs tab.
                "missing_variants": [str(variant) for variant in row.missing_variants],
            }
            for row in rows
        ],
    }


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
