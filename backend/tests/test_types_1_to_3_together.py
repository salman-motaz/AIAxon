"""Types 1–3 (and 4) together on one demo store (S-3.6): the seed script's own code
(scripts/seed_demo_store.py) on a shorter history, in aiaxon_test.

The store is written as the owner; every job runs as the API's role (Row-Level
Security on), in the worker's order: daily sales -> forecast -> seasons (DraftLLM,
then the owner confirms all seasons but two) -> profit, reorder, dead stock, promote
-> alerts.

Demo dates are fixed, so the test never depends on the real date:
  2026-12-29 (middle of winter): umbrellas 8 in stock, ~3 a day -> a normal reorder.
  2027-03-25 (end of winter): winter ends 03-31, before a 7-day delivery (04-01)
             -> no umbrella order at all.

Hand numbers (defaults: VAT 18%, minimum margin 15%, at most 30% off, lead time 7):
  night light 117.00, cost 60: floor 60 / 0.85 × 1.18 = 83.29 -> 84; 117 × 0.7 = 81.9
      -> 82 < 84 -> 84.00 (28.2% off). Approve -> 84.00 / compare_at 117.00; undo ->
      117.00 / none, exactly.
  earbuds 59.00 -> 59 / 1.18 = 50.00 without VAT, cost 55.00 -> a loss of 5.00 a unit.
  tablet stand 49.00, cost 34: floor 34 / 0.85 × 1.18 = 47.2 -> 48, under 5% off 49
      -> no discount; bundle with the phone case (cost 15): floor 49 / 0.85 × 1.18 =
      68.02 -> 69; (49 + 49) × 0.85 = 83.3 -> 84 < 98 -> bundle 84.00.
"""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.stats.routes import get_now
from scripts.seed_demo_store import (
    DEMO_STORE,
    PRODUCTS,
    demo_clicks,
    demo_now,
    generate_orders,
    product_ref,
    run_jobs,
    write_demo_store,
)

WINTER = date(2026, 12, 29)
END_OF_WINTER = date(2027, 3, 25)
DAYS = 150  # enough for 60-day dead stock and two 28-day trend windows; fast
EMAIL = "demo-owner@example.com"


@pytest.fixture
async def demo(test_db):
    """The owner's account, plus a Shopify store and a second 'demo' store that a
    re-run must never touch. Removed after the test."""
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("INSERT INTO core.accounts (email) VALUES (%s)", (EMAIL,))
        others = [
            conn.execute(
                "INSERT INTO core.stores (platform, platform_store_id, name)"
                " VALUES (%s, %s, 'Other') RETURNING id",
                (platform, address),
            ).fetchone()[0]
            for platform, address in (("shopify", "other.myshopify.com"), ("demo", "other.demo"))
        ]
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield engine, others
    await engine.dispose()
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("TRUNCATE core.stores, core.accounts CASCADE")


async def make(test_db, engine, as_of):
    store, account = write_demo_store(test_db.admin, EMAIL, as_of, days=DAYS)
    counts = await run_jobs(store, engine, account, demo_now(as_of))
    return store, account, counts


def pending(test_db, store):
    """{(type, reason, product handle): (numbers, related handle)} of the pending decisions."""
    handles = {product_ref(p): p.handle for p in PRODUCTS}
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute(
            "SELECT d.id, d.type, d.reason, p.platform_id, d.numbers, r.platform_id"
            " FROM core.decisions d LEFT JOIN core.products p ON p.id = d.product_id"
            " LEFT JOIN core.products r ON r.id = d.related_product_id"
            " WHERE d.store_id = %s AND d.status = 'pending'",
            (store,),
        ).fetchall()
    return {
        (r[1], r[2], handles.get(r[3])): (r[0], {n["name"]: n["value"] for n in r[4]}, r[5])
        for r in rows
    }


def variant_price(test_db, store, handle):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT v.price, v.compare_at_price FROM core.variants v"
            " JOIN core.products p ON p.id = v.product_id"
            " WHERE v.store_id = %s AND p.platform_id = %s",
            (store, f"demo://product/{handle}"),
        ).fetchone()


def test_the_generated_history_is_the_same_every_run_and_follows_the_seasons():
    first, last = date(2026, 1, 1), date(2026, 12, 28)
    orders = generate_orders(PRODUCTS, first, last)
    assert orders == generate_orders(PRODUCTS, first, last)  # fixed seed

    def months_sold(handle):
        return {
            o.processed_at.month
            for o in orders
            for line in o.lines
            if line.product.handle == handle and o.processed_at.day not in (1, 30, 31)
        }

    assert months_sold("umbrella") <= {11, 12, 1, 2, 3}
    assert months_sold("summer-shirt") <= {5, 6, 7, 8, 9}
    # Dead stock: the night light sells nothing in its last 120 days.
    night = [o for o in orders for line in o.lines if line.product.handle == "night-light"]
    assert night and max(o.processed_at.date() for o in night) < date(2026, 8, 31)
    assert all(o.processed_at.tzinfo is not None for o in orders)


@pytest.mark.anyio
async def test_types_1_to_3_on_one_demo_store(test_db, demo, log_in):
    engine, _ = demo
    store, account, counts = await make(test_db, engine, WINTER)
    assert counts["daily_sales_rows"] > 0 and counts["forecast_rows"] > 0
    # Every season confirmed but the charger's and the towel's (left for the demo's banner).
    assert counts["seasons_confirmed"] == len(PRODUCTS) - 2

    found = pending(test_db, store)
    kinds = set(found)
    # Type 2: the earbuds sell at a loss (50.00 without VAT, cost 55.00).
    assert ("profit", "loss", "earbuds") in kinds
    # Type 2 (S-6.2): the lunch box's cost went 30 -> 33 (+10.0%) 10 days ago; 49.00 /
    # 1.18 = 41.53, profit per unit 41.53 - 33 = 8.53. (M-6.1): the desk organizer earns
    # 6.00 a unit on the price alone, but delivery and fees make it lose: stop selling.
    _, rise, _ = found[("profit", "cost_rise", "lunch-box")]
    assert (rise["rise_percent"], rise["profit_per_unit"]) == ("10.0", "8.53")
    _, stop, _ = found[("profit", "stop_selling", "desk-organizer")]
    assert stop["contribution"].startswith("-")
    assert [k for k in kinds if k[1] == "stop_selling"] == [
        ("profit", "stop_selling", "desk-organizer")
    ]
    # Type 1: the umbrellas in the middle of winter get a normal order. The charger's
    # season is not confirmed (left for the demo): a smaller, low-confidence order, cover
    # 9 / 2.29 = 3.9 days, marked "season not confirmed".
    assert ("reorder", "reorder", "umbrella") in kinds
    charger_id, charger, _ = found[("reorder", "reorder_capped", "charger")]
    assert (charger["units_in_stock"], charger["days_of_cover"]) == ("9", "3.9")
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute(
            "SELECT confidence, season_unknown FROM core.decisions WHERE id = %s", (charger_id,)
        ).fetchone() == ("low", True)
    # Type 3: a discount for the night light, a bundle for the tablet stand.
    _, light, _ = found[("dead_stock", "discount", "night-light")]
    assert (light["current_price"], light["suggested_price"]) == ("117.00", "84.00")
    assert light["discount_percent"] == "28.2"
    _, stand, partner = found[("dead_stock", "bundle", "tablet-stand")]
    assert (stand["bundle_price"], partner) == ("84.00", "demo://product/phone-case")
    # No cost: no profit and no dead-stock decision (the pen is dead, the notebook sells).
    for kind, _, handle in kinds:
        if handle in ("notebook", "pen"):
            assert kind == "reorder", (kind, handle)
    # Type 4: good margin, plenty of stock, in season, not falling; the top 3 by profit x
    # what can sell in 28 days. Water bottle 59.00 -> 50.00 - 20 = 30.00 (60.0%); screen
    # protector 39.00 -> 33.05 - 8 = 25.05 (75.8%); cushion 69.00 -> 58.47 - 25 = 33.47.
    promote = {h: n for (k, _, h), (_, n, _) in found.items() if k == "promote"}
    assert set(promote) == {"water-bottle", "screen-protector", "cushion"}
    assert promote["water-bottle"]["profit_per_unit"] == "30.00"
    assert promote["water-bottle"]["margin"] == "60.0"
    assert promote["screen-protector"]["profit_per_unit"] == "25.05"
    assert promote["cushion"]["profit_per_unit"] == "33.47"
    # Out of season in December: no order and no "dead stock" for the summer products.
    assert not any(h in ("summer-shirt", "swimsuit", "fan", "school-bag") for _, _, h in kinds)

    # The urgent umbrellas and charger were emailed once (FAKE outbox).
    with psycopg.connect(test_db.admin) as conn:
        emails = conn.execute(
            "SELECT count(*) FROM core.email_outbox WHERE store_id = %s", (store,)
        ).fetchone()[0]
    assert emails >= 2

    # The website: stats and profit work on a store with no sync run, and the history
    # counts as complete; approve the discount -> the demo store's price changes; undo.
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_now] = lambda: demo_now(WINTER)
    try:
        with TestClient(app) as client:
            log_in(client, account)
            for screen in ("stats", "profit"):
                answer = client.get(f"/stores/{store}/{screen}")
                assert answer.status_code == 200, answer.text
                assert answer.json()["complete"] is True
                assert answer.json()["synced_at"] is None

            # The Decisions banner: 2 products without a confirmed season.
            assert client.get(f"/stores/{store}/seasons").json()["unconfirmed_count"] == 2

            decision = found[("dead_stock", "discount", "night-light")][0]
            approved = client.post(f"/stores/{store}/decisions/{decision}/approve")
            assert approved.status_code == 200, approved.text
            action = approved.json()["action"]
            assert (action["kind"], action["status"]) == ("discount", "done")
            assert variant_price(test_db, store, "night-light") == (
                Decimal("84.00"),
                Decimal("117.00"),
            )

            undone = client.post(f"/stores/{store}/actions/{action['id']}/undo")
            assert undone.status_code == 200, undone.text
            assert variant_price(test_db, store, "night-light") == (Decimal("117.00"), None)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.anyio
async def test_at_the_end_of_winter_the_umbrellas_get_no_order(test_db, demo):
    engine, _ = demo
    store, _, _ = await make(test_db, engine, END_OF_WINTER)
    kinds = set(pending(test_db, store))
    assert not any(kind == "reorder" and h == "umbrella" for kind, _, h in kinds)
    assert not any(kind == "reorder" and h == "gloves" for kind, _, h in kinds)
    # Never an ad for a winter product 6 days before the end of winter.
    assert not any(kind == "promote" and h in ("gloves", "umbrella") for kind, _, h in kinds)
    # The rest still works on that date: the charger still runs out, the earbuds lose.
    assert ("reorder", "reorder_capped", "charger") in kinds
    assert ("profit", "loss", "earbuds") in kinds
    with psycopg.connect(test_db.admin) as conn:
        season = conn.execute(
            "SELECT s.season, s.status FROM core.product_seasons s"
            " JOIN core.products p ON p.id = s.product_id"
            " WHERE p.store_id = %s AND p.platform_id = 'demo://product/umbrella'",
            (store,),
        ).fetchone()
    assert season == ("winter", "confirmed")


@pytest.mark.anyio
async def test_a_second_run_replaces_only_the_demo_store(test_db, demo):
    engine, others = demo
    first = write_demo_store(test_db.admin, EMAIL, WINTER, days=30)[0]
    second = write_demo_store(test_db.admin, EMAIL, WINTER, days=30)[0]
    with psycopg.connect(test_db.admin) as conn:
        ids = {row[0] for row in conn.execute("SELECT id FROM core.stores")}
        demo_stores = conn.execute(
            "SELECT count(*) FROM core.stores WHERE platform_store_id = %s", (DEMO_STORE,)
        ).fetchone()[0]
        products = conn.execute(
            "SELECT count(*) FROM core.products WHERE store_id = %s", (second,)
        ).fetchone()[0]
    assert first != second and first not in ids
    assert ids == {second, *others}  # the Shopify store and the other demo store stay
    assert (demo_stores, products) == (1, 26)


def test_no_account_no_store(test_db):
    with pytest.raises(LookupError):
        write_demo_store(test_db.admin, f"nobody-{uuid4()}@example.com", WINTER, days=10)


@pytest.mark.anyio
async def test_demo_clicks_fill_the_evidence_screen_and_only_on_the_demo_store(test_db, demo):
    """S-4.3: a few FAKE clicks, made by the same code as the buttons, each with its event.
    Approvals only on ask-the-owner decisions, so no demo price changes."""
    engine, (shopify, other_demo) = demo
    store, account, _ = await make(test_db, engine, WINTER)
    price = variant_price(test_db, store, "night-light")

    clicked = await demo_clicks(store, engine, account, demo_now(WINTER))

    assert [(status, kind) for status, kind, _ in clicked] == [
        ("approved", "profit"),
        ("approved", "promote"),
        ("rejected", "promote"),
    ]
    with psycopg.connect(test_db.admin) as conn:
        events = conn.execute(
            "SELECT kind, decision_type FROM core.usage_events WHERE store_id = %s ORDER BY id",
            (store,),
        ).fetchall()
        actions = conn.execute(
            "SELECT kind, status FROM core.actions WHERE store_id = %s", (store,)
        ).fetchall()
    assert events == [
        ("decision_approved", "profit"),
        ("decision_approved", "promote"),
        ("decision_rejected", "promote"),
    ]
    assert actions == [("ask_owner", "waiting_owner")] * 2
    assert variant_price(test_db, store, "night-light") == price
    for not_the_demo in (shopify, other_demo):
        with pytest.raises(ValueError):
            await demo_clicks(not_the_demo, engine, account, demo_now(WINTER))
