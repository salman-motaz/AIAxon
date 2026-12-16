"""Daily sales per variant (S-2.1), with out-of-stock and closed days marked.

The forecast learns demand from these rows. A zero-sales day is only "no
demand" if the product could be bought, so wrong flags are dangerous both ways:
- missing a stock-out teaches the model that demand fell (it under-orders);
- flagging the end of a season as a stock-out teaches it demand continued,
  which is the "120 umbrellas at the end of winter" anti-goal (intent §10).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from uuid import uuid4

import psycopg
import pytest

from app.sales.daily import (
    ReturnLine,
    SaleLine,
    VariantInfo,
    build_daily_sales,
    unusual_zero_days,
)
from app.sales.daily_job import rebuild_daily_sales


def series(*parts):
    """series((2, 30), (0, 7)) -> 30 days selling 2, then 7 days selling 0."""
    out = []
    for value, days in parts:
        out += [value] * days
    return out


# ---- the rule: which zero-sales days are unusual? -----------------------------


def test_a_steady_seller_that_stops_for_a_week_and_comes_back_was_out_of_stock():
    # 2 a day: 7 days with none has a chance of e^-14 ≈ 0.0000008.
    units = series((2, 30), (0, 7), (2, 30))
    assert unusual_zero_days(units) == set(range(30, 37))


def test_the_end_of_a_season_is_not_a_stock_out():
    # Umbrellas: 2 a day all winter, then nothing until the data ends.
    assert unusual_zero_days(series((2, 60), (0, 90))) == set()


def test_a_season_that_comes_back_months_later_is_not_a_stock_out():
    # Nothing for 4 months, then winter again: longer than 6 weeks -> a season, not a gap.
    assert unusual_zero_days(series((2, 60), (0, 120), (2, 60))) == set()


def test_sales_that_come_back_weak_mean_demand_fell_not_stock():
    # Back at 0.2 a day after a 10-day pause: less than half of 2 a day -> not flagged.
    units = series((2, 30), (0, 10), *[(1, 1), (0, 4)] * 6)
    assert unusual_zero_days(units) == set()


def test_dead_stock_is_not_a_stock_out():
    # Sold, then nothing for 5 months up to today (seed case: in stock, no sales).
    assert unusual_zero_days(series((1, 200), (0, 150))) == set()


def test_a_slow_seller_often_has_quiet_weeks():
    # One sale every 10 days: 10 quiet days has a chance of e^-1 ≈ 37% -> normal.
    units = series(*[(1, 1), (0, 9)] * 6, (0, 10), *[(1, 1), (0, 9)] * 6)
    assert unusual_zero_days(units) == set()


def test_a_slow_sellers_quiet_month_is_not_judged():
    # Found on the dev store: about 1 sale a week, then 35 quiet days, then sales again.
    # e^(-0.14 x 35) ≈ 0.7% looks unlikely, but slow sellers do this by chance.
    units = series(*[(1, 1), (0, 6)] * 4, (0, 35), *[(1, 1), (0, 6)] * 4)
    assert unusual_zero_days(units) == set()


def test_not_enough_history_before_means_no_guess():
    # Only 10 days before the pause: we can't know its usual pace yet.
    assert unusual_zero_days(series((3, 10), (0, 7), (3, 30))) == set()


# ---- the daily rows -------------------------------------------------------------

DAY1 = date(2026, 1, 1)
UMBRELLA, SHIRT = uuid4(), uuid4()
PRODUCT_U, PRODUCT_S = uuid4(), uuid4()


def day(n):
    return DAY1 + timedelta(days=n)


def build(sales, returns=(), snapshots=None, last=None, variants=None):
    last = last or day(2)
    variants = variants or [VariantInfo(UMBRELLA, PRODUCT_U), VariantInfo(SHIRT, PRODUCT_S)]
    return build_daily_sales(variants, sales, list(returns), snapshots or {}, DAY1, last)


def row(rows, variant, n):
    (found,) = [r for r in rows if r.variant_id == variant and r.day == day(n)]
    return found


def test_every_variant_gets_a_row_every_day_including_zero_days():
    rows = build([SaleLine(UMBRELLA, DAY1, "o1", 1, D("50.00"))])
    assert len(rows) == 2 * 3  # 2 variants x 3 days
    assert row(rows, SHIRT, 1).units_sold == 0 and row(rows, SHIRT, 1).net_sales == D("0")


def test_units_orders_and_money_add_up_per_day():
    # Two orders of umbrellas on day 1: 2 + 1 units, 198.30 + 99.15 without VAT.
    sales = [
        SaleLine(UMBRELLA, DAY1, "o1", 2, D("198.30")),
        SaleLine(UMBRELLA, DAY1, "o2", 1, D("99.15")),
    ]
    returns = [ReturnLine(UMBRELLA, day(1), 1, D("99.15"))]  # one comes back the next day
    rows = build(sales, returns)
    first = row(rows, UMBRELLA, 0)
    assert (first.units_sold, first.orders, first.net_sales) == (3, 2, D("297.45"))
    second = row(rows, UMBRELLA, 1)
    assert (second.units_returned, second.returns_value) == (1, D("99.15"))


def test_saved_stock_snapshots_say_for_sure():
    snapshots = {(UMBRELLA, day(1)): 0, (UMBRELLA, day(2)): 12}
    rows = build([], snapshots=snapshots)
    assert (row(rows, UMBRELLA, 1).stock_status, row(rows, UMBRELLA, 1).stock_end) == (
        "out_of_stock",
        0,
    )
    assert row(rows, UMBRELLA, 2).stock_status == "in_stock"
    assert row(rows, UMBRELLA, 0).stock_status == "unknown"  # no snapshot that day


def umbrella_gap_while_shirts_sell():
    """Umbrellas: 2 a day, none on days 30-36. Shirts keep selling, so the store was open."""
    umbrellas = [
        SaleLine(UMBRELLA, day(n), f"u{n}", 2, D("100")) for n in range(67) if not 30 <= n < 37
    ]
    shirts = [SaleLine(SHIRT, day(n), f"s{n}", 1, D("40")) for n in range(67)]
    return umbrellas + shirts


def test_an_inferred_gap_is_marked_likely_out():
    rows = build(umbrella_gap_while_shirts_sell(), last=day(66))
    flagged = {(r.variant_id, r.day) for r in rows if r.stock_status == "likely_out"}
    assert flagged == {(UMBRELLA, day(n)) for n in range(30, 37)}
    assert not any(r.store_closed for r in rows)


def test_bulk_orders_with_a_quiet_day_between_are_not_stock_outs():
    # One customer order of 24 every second day: 12 units a day on average, yet
    # a day without an order is normal. Units arrive in lumps, orders one by one,
    # so the rule counts orders (found on the Online Retail II data in S-2.2,
    # where counting units flagged 12.5% of all days).
    umbrellas = [SaleLine(UMBRELLA, day(n), f"u{n}", 24, D("1200")) for n in range(0, 90, 2)]
    shirts = [SaleLine(SHIRT, day(n), f"s{n}", 1, D("40")) for n in range(90)]
    rows = build(umbrellas + shirts, last=day(89))
    assert not any(r.stock_status == "likely_out" for r in rows)


def test_a_snapshot_wins_over_a_guess():
    snapshots = {(UMBRELLA, day(31)): 5}
    rows = build(umbrella_gap_while_shirts_sell(), snapshots=snapshots, last=day(66))
    assert row(rows, UMBRELLA, 31).stock_status == "in_stock"
    assert row(rows, UMBRELLA, 32).stock_status == "likely_out"


def test_a_day_a_busy_store_had_no_orders_at_all_is_a_closed_day():
    # 10 orders a day every day, except day 40 (e.g. a holiday): e^-10 ≈ 0.00005.
    sales = [
        SaleLine(UMBRELLA, day(n), f"o{n}-{k}", 1, D("10"))
        for n in range(70)
        if n != 40
        for k in range(10)
    ]
    rows = build(sales, last=day(69), variants=[VariantInfo(UMBRELLA, PRODUCT_U)])
    assert {r.day for r in rows if r.store_closed} == {day(40)}
    assert row(rows, UMBRELLA, 40).stock_status == "unknown"  # closed, not out of stock


def test_a_small_store_with_quiet_days_is_never_marked_closed():
    # Our dev store: under 1 order a day, so days without orders are normal.
    sales = [SaleLine(UMBRELLA, day(n), f"o{n}", 1, D("10")) for n in range(0, 90, 2)]
    rows = build(sales, last=day(89), variants=[VariantInfo(UMBRELLA, PRODUCT_U)])
    assert not any(r.store_closed for r in rows)


def test_a_variant_starts_on_its_first_day_not_before():
    late = VariantInfo(SHIRT, PRODUCT_S, first_day=day(1))  # added to the store on day 1
    rows = build([], variants=[VariantInfo(UMBRELLA, PRODUCT_U), late])
    assert sorted(r.day for r in rows if r.variant_id == SHIRT) == [day(1), day(2)]


# ---- built from the synced database (fake Shopify, real test database) ----------


def query(test_db, sql, *params):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(sql, params).fetchall()


@pytest.mark.anyio
async def test_rebuilt_from_synced_orders_with_money_without_vat(fake_store, test_db):
    await fake_store.run()  # history: 13 Dec 2025 12:00 UTC .. 13 Dec 2026
    tomorrow = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    written = await rebuild_daily_sales(fake_store.store_id, fake_store.engine, now=tomorrow)

    # 2 variants x 366 days (13 Dec 2025 .. 13 Dec 2026, Jerusalem days), zeros included.
    assert written == 2 * 366
    assert query(test_db, "SELECT min(day)::text, max(day)::text FROM mart.daily_sales") == [
        ("2025-12-13", "2026-12-13")
    ]
    # #1001: 2 x 59.90 = 119.80 with 18.27 VAT inside -> 101.53. #1003 is a test order.
    # #1002: 39.90 with 6.09 VAT inside -> 33.81, returned on 5 Mar -> 33.81 back.
    assert query(
        test_db,
        """
        SELECT day::text, units_sold, net_sales, units_returned, returns_value
        FROM mart.daily_sales WHERE units_sold > 0 OR units_returned > 0 ORDER BY day""",
    ) == [
        ("2025-12-20", 2, D("101.5300"), 0, D("0.0000")),
        ("2026-03-01", 1, D("33.8100"), 0, D("0.0000")),
        ("2026-03-05", 0, D("0.0000"), 1, D("33.8100")),
    ]
    # Today's snapshot from the sync (13 Dec) is a sure stock status.
    assert query(
        test_db,
        "SELECT DISTINCT stock_status, stock_end FROM mart.daily_sales WHERE day = '2026-12-13'",
    ) == [("in_stock", 120)]


@pytest.mark.anyio
async def test_rebuilding_replaces_not_adds(fake_store, test_db):
    await fake_store.run()
    tomorrow = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
    await rebuild_daily_sales(fake_store.store_id, fake_store.engine, now=tomorrow)
    await rebuild_daily_sales(fake_store.store_id, fake_store.engine, now=tomorrow)
    assert query(test_db, "SELECT count(*) FROM mart.daily_sales") == [(2 * 366,)]


@pytest.mark.anyio
async def test_no_finished_sync_means_nothing_to_build(fake_store, test_db):
    assert await rebuild_daily_sales(fake_store.store_id, fake_store.engine) == 0
