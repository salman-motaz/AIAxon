"""The sync against the shapes a real store can send (S-4.1), on the FAKE Shopify.

Untracked inventory, lines of deleted products, odd refunds, another currency,
a weekly closed day, and long Hebrew titles. The sync runs on 13 Dec 2026 12:00 UTC;
the figures are read the next day, so 13 Dec is a complete day.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest

from app.db import store_session
from app.deadstock.decisions import dead_stock_decisions
from app.deadstock.load import load_dead_stock
from app.forecast.job import forecast_store
from app.forecast.simple import History
from app.profit.decisions import profit_decisions
from app.profit.load import load_profit
from app.promote.load import load_promote
from app.reorder.load import load_reorder
from app.sales.daily import SaleLine, VariantInfo, build_daily_sales
from app.sales.daily_job import rebuild_daily_sales
from app.stats.routes import Days, store_stats
from tests import shopify_fixtures as fx

LATER = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
D = Decimal


def query(test_db, sql, *params):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(sql, params).fetchall()


async def load(fake_store, loader, *args):
    async with store_session(fake_store.store_id, fake_store.engine) as conn:
        return await loader(conn, *args)


async def stats(fake_store):
    return await store_stats(
        fake_store.store_id, fake_store.account, fake_store.engine, LATER, Days.month
    )


async def sync(fake_store):
    await fake_store.run()
    await rebuild_daily_sales(fake_store.store_id, fake_store.engine, now=LATER)


# ---- 1. untracked inventory: the stock is unknown, never 0 ------------------------


@pytest.mark.anyio
async def test_a_product_with_no_tracked_variant_has_unknown_stock(fake_store, test_db):
    # Shopify still sends a quantity (0) for an untracked variant: it means nothing.
    fake_store.shopify.variants[0] = fx.variant(
        10, 1, cost="10.00", stock={fx.LOCATION["id"]: 0}, tracked=False
    )
    fake_store.shopify.orders.clear()
    await sync(fake_store)

    product = query(test_db, "SELECT id FROM core.products WHERE title = 'מטריה'")[0][0]
    rows = {r["title"]: r for r in (await stats(fake_store))["stock"]}
    assert rows["מטריה"]["available"] is None
    assert (await stats(fake_store))["products"]["out_of_stock"] == 0
    assert query(test_db, "SELECT count(*) FROM core.stock_snapshots") == [(1,)]  # the shirt only

    reorder = await load(fake_store, load_reorder, LATER)
    assert product not in {v.product_id for v in reorder.variants}
    # Old enough and never sold: only the unknown stock keeps it from being "dead".
    dead = await load(fake_store, load_dead_stock, LATER)
    assert product not in {d.product_id for d in dead_stock_decisions(dead)}
    promote = await load(fake_store, load_promote, LATER)
    assert [p.stock for p in promote.products if p.product_id == product] == [None]


# ---- 2. a line of a product deleted from the store --------------------------------


@pytest.mark.anyio
async def test_a_line_of_a_deleted_product_counts_in_sales_but_gets_no_decision(
    fake_store, test_db
):
    # 118.00 with 18.00 VAT inside -> 100.00 net. No variant id, no product id.
    fake_store.shopify.orders[:] = [
        fx.order(1, "2026-12-10T10:00:00Z", [fx.line(1, None, "59.0", 2, "18.0")], "118.0", "18.0")
    ]
    await sync(fake_store)

    body = await stats(fake_store)
    assert (body["sales"]["units_sold"], body["sales"]["net_sales"]) == (2, "100.00")
    assert [(r["product_id"], r["deleted"]) for r in body["sold_products"]] == [(None, True)]
    assert query(test_db, "SELECT count(*) FROM mart.daily_sales WHERE units_sold > 0") == [(0,)]
    profit = await load(fake_store, load_profit, LATER, 30)
    assert profit_decisions(profit.rows, 30) == []


# ---- 3. refunds that are larger than the line, or have no line ---------------------


@pytest.mark.anyio
async def test_a_refund_of_more_units_than_sold_returns_only_the_units_sold(fake_store, test_db):
    # 1 unit sold at 59.00 (9.00 VAT inside, net 50.00), cost 10.00. The refunds say
    # 2 units came back, restocked, and give back 118.00 (net 100.00).
    fake_store.shopify.variants[0] = fx.variant(10, 1, cost="10.00")
    fake_store.shopify.orders[:] = [
        fx.order(
            1,
            "2026-12-10T10:00:00Z",
            [fx.line(1, 10, "59.0", 1, "9.0")],
            "59.0",
            "9.0",
            refunds=[
                fx.refund(1, 1, 1, "59.0", "9.0", "2026-12-11T09:00:00Z"),
                fx.refund(2, 1, 1, "59.0", "9.0", "2026-12-11T10:00:00Z"),
            ],
            refunded="118.0",
        )
    ]
    # A purchase cost in force on the sale date (the synced one starts at the sync).
    await sync(fake_store)
    query(test_db, "UPDATE core.variant_costs SET valid_from = NULL RETURNING 1")

    assert query(test_db, "SELECT quantity FROM core.refund_lines ORDER BY platform_id") == [
        (1,),
        (0,),
    ]
    body = await stats(fake_store)
    sales = body["sales"]
    assert (sales["units_sold"], sales["units_returned"]) == (1, 1)
    assert body["sold_products"][0]["net_units"] == 0
    assert sales["returns"] == "100.00"  # the money really left: kept as it is
    assert query(test_db, "SELECT min(units_sold) FROM mart.daily_sales") == [(0,)]
    # Contribution: 50 revenue − 10 cost − 100 returned + 10 restocked (1 unit) = −50.
    profit = await load(fake_store, load_profit, LATER, 30)
    total = profit.contribution_totals.sums
    assert (total.returned_units, total.restocked_cost, total.amount) == (1, D("10"), D("-50"))


@pytest.mark.anyio
async def test_a_shipping_only_refund_returns_no_units(fake_store, test_db):
    # 59.00 product + 30.00 shipping; only the shipping is given back.
    shipping_refund = fx.refund(
        1, 1, 1, "0", "0", "2026-12-11T09:00:00Z", shipping=("25.42", "4.58")
    )
    shipping_refund["refundLineItems"] = fx.page([])
    fake_store.shopify.variants[0] = fx.variant(10, 1, cost="10.00")
    fake_store.shopify.orders[:] = [
        fx.order(
            1,
            "2026-12-10T10:00:00Z",
            [fx.line(1, 10, "59.0", 1, "9.0")],
            "89.0",
            "13.58",
            shipping="30.0",
            shipping_tax="4.58",
            refunds=[shipping_refund],
            refunded="30.0",
        )
    ]
    await sync(fake_store)
    query(test_db, "UPDATE core.variant_costs SET valid_from = NULL RETURNING 1")

    assert query(test_db, "SELECT count(*) FROM core.refund_lines") == [(0,)]
    sales = (await stats(fake_store))["sales"]
    assert (sales["units_sold"], sales["units_returned"], sales["returns"]) == (1, 0, "0.00")
    profit = await load(fake_store, load_profit, LATER, 30)
    total = profit.contribution_totals.sums
    assert total.amount == D("40")  # 50 − 10; shipping left out, and said so
    assert "shipping_cost" in total.missing and "refunds" not in total.missing


# ---- 4. an order in another currency ----------------------------------------------


@pytest.mark.anyio
async def test_an_order_in_another_currency_is_in_no_money_figure(fake_store, test_db, caplog):
    fake_store.shopify.variants[0] = fx.variant(10, 1, cost="10.00")
    fake_store.shopify.orders[:] = [
        # ILS: 59.00 with 9.00 VAT inside -> 50.00 net.
        fx.order(1, "2026-12-10T10:00:00Z", [fx.line(1, 10, "59.0", 1, "9.0")], "59.0", "9.0"),
        # USD: must not be added to the ILS figures.
        fx.order(
            2,
            "2026-12-10T11:00:00Z",
            [fx.line(2, 10, "777.0", 3, "355.58")],
            "2331.0",
            "355.58",
            currency="USD",
            refunds=[fx.refund(1, 2, 1, "777.0", "118.53", "2026-12-11T09:00:00Z")],
            refunded="777.0",
        ),
    ]
    with caplog.at_level(logging.WARNING):
        await sync(fake_store)

    assert "#2" in caplog.text and "USD" in caplog.text  # the reason is logged ...
    assert "777" not in caplog.text and "2331" not in caplog.text  # ... without amounts
    body = await stats(fake_store)
    assert body["sales"] == {
        "orders": 1,
        "units_sold": 1,
        "units_returned": 0,
        "gross_sales": "50.00",
        "discounts": "0.00",
        "returns": "0.00",
        "net_sales": "50.00",
        "shipping": "0.00",
        "taxes": "9.00",
        "total_sales": "59.00",
    }
    assert query(
        test_db,
        "SELECT sum(units_sold), sum(net_sales), sum(units_returned), sum(returns_value)"
        " FROM mart.daily_sales",
    ) == [(1, D("50.0000"), 0, D("0.0000"))]
    profit = await load(fake_store, load_profit, LATER, 30)
    assert (profit.totals.revenue, profit.contribution_totals.orders) == (D("50"), 1)
    assert profit.contribution_totals.sums.returns == 0


# ---- 5. closed every Saturday ------------------------------------------------------


def test_a_store_closed_on_saturdays_is_forecast_zero_on_saturdays():
    # 16 weeks from Sunday 2 Aug 2026, ending on a Friday. 10 orders of 1 unit every
    # day but Saturday. A closed day is only recognised in a busy store: at this pace
    # (8.57 a day) one quiet day has a chance of e^−8.57 < 0.1% (app/sales/daily.py).
    first, last = date(2026, 8, 2), date(2026, 11, 20)
    variant = VariantInfo(uuid4(), uuid4())
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    sales = [
        SaleLine(variant.variant_id, day, f"{day}-{n}", 1, D("10"))
        for day in days
        if day.weekday() != 5
        for n in range(10)
    ]
    rows = build_daily_sales([variant], sales, [], {}, first, last)
    closed = [r.day for r in rows if r.store_closed]
    # The first 4 Saturdays have too little history before them to judge.
    assert closed == [d for d in days[28:] if d.weekday() == 5]

    history = History([r.units_sold for r in rows], [not r.store_closed for r in rows])
    origin = last + timedelta(days=1)  # a Saturday
    units = forecast_store({"v": history}, origin, set(closed))["v"].units
    assert units == [0.0 if n % 7 == 0 else 10.0 for n in range(28)]


# ---- 6. long Hebrew titles with RTL marks and emoji --------------------------------


@pytest.mark.anyio
async def test_a_long_hebrew_title_is_saved_and_shown_unchanged(fake_store, test_db):
    start = '\u200fמטרייה ‏\u202bגדולה\u202c ☂️ 👨‍👩‍👧 "XL" <b> & 50% '
    title = start + "א" * (255 - len(start))
    assert len(title) == 255
    fake_store.shopify.products[0] = fx.product(1, title)
    fake_store.shopify.orders[:] = [
        fx.order(1, "2026-12-10T10:00:00Z", [fx.line(1, 10, "59.0", 1, "9.0")], "59.0", "9.0")
    ]
    await sync(fake_store)

    sql = "SELECT title FROM core.products WHERE platform_id = 'gid://shopify/Product/1'"
    assert query(test_db, sql) == [(title,)]
    body = await stats(fake_store)
    assert title in [r["title"] for r in body["sold_products"]]
    assert title in [r["title"] for r in body["stock"]]
