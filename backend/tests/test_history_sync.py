"""History sync end to end (S-1.3): fake Shopify -> our adapter -> real test database.

Checks: raw first then cleaned, exact money, running twice changes nothing,
price history, stock, a failed sync is recorded, one sync at a time, store
isolation, and the token never lands in the data.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest

from app.sync.runs import SyncAlreadyRunning, start_run
from tests import shopify_fixtures as fx

TOKEN = fx.TOKEN
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


@pytest.fixture
async def setup(fake_store):
    s = fake_store
    return s.store_id, s.shopify, s.run, s.engine


def query(test_db, sql, *params):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(sql, params).fetchall()


@pytest.mark.anyio
async def test_sync_saves_raw_and_cleaned_data(setup, test_db):
    store_id, _, run, _ = setup
    counts = await run()

    assert counts == {"products": 2, "variants": 2, "variants_skipped": 0, "orders": 3}
    assert query(
        test_db, "SELECT kind, count(*) FROM raw.platform_records GROUP BY kind ORDER BY kind"
    ) == [("order", 3), ("product", 2), ("variant", 2)]
    assert query(test_db, "SELECT name, timezone, currency FROM core.stores") == [
        ("aiaxon-dev", "Asia/Jerusalem", "ILS")
    ]
    assert query(test_db, "SELECT title FROM core.products ORDER BY title") == [
        ("חולצת קיץ",),
        ("מטריה",),
    ]
    # Money arrives exact, as Decimal from NUMERIC, never float.
    assert query(
        test_db, "SELECT name, total_price, shipping_tax, is_test FROM core.orders ORDER BY name"
    ) == [
        ("#1001", Decimal("119.8000"), Decimal("0.0000"), False),
        ("#1002", Decimal("69.9000"), Decimal("4.5800"), False),
        ("#1003", Decimal("59.9000"), Decimal("0.0000"), True),
    ]
    # Each order line points at our own variant row.
    assert query(
        test_db,
        """
        SELECT o.name, l.quantity, v.platform_id FROM core.order_lines l
        JOIN core.orders o ON o.id = l.order_id JOIN core.variants v ON v.id = l.variant_id
        ORDER BY o.name""",
    ) == [
        ("#1001", 2, "gid://shopify/ProductVariant/10"),
        ("#1002", 1, "gid://shopify/ProductVariant/20"),
        ("#1003", 1, "gid://shopify/ProductVariant/10"),
    ]
    assert query(
        test_db, "SELECT quantity, subtotal, tax, order_line_id IS NOT NULL FROM core.refund_lines"
    ) == [(1, Decimal("39.9000"), Decimal("6.0900"), True)]
    assert query(test_db, "SELECT available FROM core.stock_levels ORDER BY available") == [
        (120,),
        (120,),
    ]
    assert query(test_db, "SELECT status, counts->>'orders' FROM core.sync_runs") == [("done", "3")]


@pytest.mark.anyio
async def test_returns_shipping_and_fees_are_saved_and_updated(setup, test_db):
    """M-2.4: restock of each return, shipping lines and payment fees of each order."""
    _, shopify, run, _ = setup
    # #1002 paid by Shopify Payments (fee 2.30); #1001 by bank transfer (fee not known).
    shopify.orders[0]["transactions"] = [fx.transaction("SALE", gateway="manual")]
    shopify.orders[1]["transactions"] = [fx.transaction("SALE", fees=("2.30",))]
    await run()
    sql = "SELECT name, shipping_lines, payment_fees FROM core.orders ORDER BY name"
    assert query(test_db, sql) == [
        ("#1001", 0, None),
        ("#1002", 1, Decimal("2.3000")),
        ("#1003", 0, None),
    ]
    assert query(test_db, "SELECT restocked FROM core.refund_lines") == [(True,)]
    # #1002's refund gave back the shirt, not the shipping: 0 refunded for shipping.
    sql = "SELECT shipping_refunded FROM core.orders WHERE name = '#1002'"
    assert query(test_db, sql) == [(Decimal("0.0000"),)]

    # The next sync reads the order again: the new answer replaces the old one.
    shopify.orders[1]["refunds"][0]["refundLineItems"]["nodes"][0]["restockType"] = "NO_RESTOCK"
    shopify.orders[1]["transactions"].append(fx.transaction("SALE", gateway="paypal"))
    await run(now=NOW + timedelta(hours=1))
    assert query(test_db, "SELECT restocked FROM core.refund_lines") == [(False,)]
    assert query(test_db, "SELECT payment_fees FROM core.orders WHERE name = '#1002'") == [(None,)]


@pytest.mark.anyio
async def test_orders_are_asked_for_the_last_12_months(setup):
    _, shopify, run, _ = setup
    await run()
    searches = {
        r["variables"].get("search") for r in shopify.requests if "search" in r["variables"]
    }
    assert searches == {"processed_at:>='2025-12-13T12:00:00Z'"}  # NOW − 365 days


@pytest.mark.anyio
async def test_running_twice_makes_no_duplicates(setup, test_db):
    _, _, run, _ = setup
    await run()
    await run()
    for table in (
        "core.products",
        "core.variants",
        "core.orders",
        "core.order_lines",
        "core.refund_lines",
        "core.variant_prices",
        "raw.platform_records",
    ):
        first = query(test_db, f"SELECT count(*) FROM {table}")[0][0]
        assert (
            first
            == {
                "core.products": 2,
                "core.variants": 2,
                "core.orders": 3,
                "core.order_lines": 3,
                "core.refund_lines": 1,
                "core.variant_prices": 2,
                "raw.platform_records": 7,
            }[table]
        ), table
    assert query(test_db, "SELECT status FROM core.sync_runs") == [("done",), ("done",)]


@pytest.mark.anyio
async def test_a_price_change_keeps_the_old_price_in_history(setup, test_db):
    _, shopify, run, _ = setup
    await run()
    shopify.variants[0] = fx.variant(10, 1, "49.90")  # the umbrella goes on sale
    await run(now=NOW + timedelta(days=1))
    assert query(
        test_db,
        """
        SELECT p.price, p.valid_to IS NULL FROM core.variant_prices p
        JOIN core.variants v ON v.id = p.variant_id
        WHERE v.platform_id = 'gid://shopify/ProductVariant/10' ORDER BY p.valid_from""",
    ) == [
        (Decimal("59.9000"), False),
        (Decimal("49.9000"), True),
    ]


@pytest.mark.anyio
async def test_stock_follows_the_store(setup, test_db):
    _, shopify, run, _ = setup
    await run()
    shopify.variants[0] = fx.variant(10, 1, stock={"gid://shopify/Location/2": 5})  # moved
    await run()
    assert query(
        test_db,
        """
        SELECT s.location_platform_id, s.available FROM core.stock_levels s
        JOIN core.variants v ON v.id = s.variant_id
        WHERE v.platform_id = 'gid://shopify/ProductVariant/10'""",
    ) == [("gid://shopify/Location/2", 5)]


@pytest.mark.anyio
async def test_a_variant_whose_product_we_have_not_seen_is_skipped_not_crashed(setup, test_db):
    _, shopify, run, _ = setup
    shopify.variants.append(fx.variant(30, 3))  # product 3 was added after products were read
    counts = await run()
    assert (counts["variants"], counts["variants_skipped"]) == (2, 1)


@pytest.mark.anyio
async def test_a_failed_sync_is_recorded_and_the_next_one_can_run(setup, test_db):
    _, shopify, run, _ = setup
    shopify.orders[0]["lineItems"]["pageInfo"]["hasNextPage"] = True  # something we can't read
    with pytest.raises(Exception, match="lines of order #1001"):
        await run()
    assert query(
        test_db,
        "SELECT status, error LIKE 'PlatformDataError: lines of order #1001%%' FROM core.sync_runs",
    ) == [("failed", True)]

    shopify.orders[0]["lineItems"]["pageInfo"]["hasNextPage"] = False
    await run()
    assert {row[0] for row in query(test_db, "SELECT status FROM core.sync_runs")} == {
        "failed",
        "done",
    }


@pytest.mark.anyio
async def test_only_one_sync_of_a_store_at_a_time(setup):
    store_id, _, run, engine = setup
    await start_run(engine, store_id, NOW)  # another sync is running right now
    with pytest.raises(SyncAlreadyRunning):
        await run()


@pytest.mark.anyio
async def test_a_sync_left_running_by_a_crash_does_not_block_forever(setup, test_db):
    store_id, _, run, engine = setup
    await start_run(engine, store_id, NOW)
    query(test_db, "UPDATE core.sync_runs SET started_at = now() - interval '4 hours' RETURNING 1")
    await run()
    assert sorted(query(test_db, "SELECT status, error FROM core.sync_runs")) == [
        ("done", None),
        ("failed", "stopped without finishing"),
    ]


@pytest.mark.anyio
async def test_another_store_sees_none_of_the_synced_data(setup, test_db):
    await setup[2]()
    other_store = "00000000-0000-0000-0000-000000000001"
    with psycopg.connect(test_db.app) as conn:  # the API's role, set to a different store
        conn.execute("SELECT set_config('app.current_store_id', %s, true)", (other_store,))
        for table in (
            "raw.platform_records",
            "core.products",
            "core.variants",
            "core.variant_prices",
            "core.stock_levels",
            "core.orders",
            "core.order_lines",
            "core.refund_lines",
            "core.sync_runs",
        ):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table


@pytest.mark.anyio
async def test_the_token_never_lands_in_the_data(setup, test_db):
    _, shopify, run, _ = setup
    await run()
    assert set(shopify.tokens) == {TOKEN}  # it was used ...
    dump = str(query(test_db, "SELECT payload FROM raw.platform_records"))
    dump += str(query(test_db, "SELECT * FROM core.sync_runs"))
    assert TOKEN not in dump  # ... but saved nowhere
