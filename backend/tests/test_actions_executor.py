"""The executor (M-3.5, M-3.6): snapshot -> change -> read back -> log, and undo.

Real database (aiaxon_test) as the API's role, so Row-Level Security is on. Rows are
inserted as the owner. The demo platform (FAKE) changes our own core.variants rows;
Shopify is FakeShopify behind an httpx2 MockTransport (no network).

Hand numbers (docs/prototype/plans/phase-3.md, Task 3.6):
- a discount on a variant at 117.00 (compare_at empty), suggested 84.00
  -> after: price 84.00, compare_at 117.00; undo -> 117.00 / empty exactly;
- a price changed in the store after our change -> undo refuses (changed_since)
  and writes nothing;
- three variants at 117.00, the second write fails -> the first is put back to
  117.00 / empty, the third was never touched, status 'failed'.
"""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege, UniqueViolation
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.actions.executor import (
    ActionRefused,
    StoreRow,
    carry_out,
    create_action,
    execute,
    executor_allowed,
    load_store,
    undo,
)
from app.config import Settings
from app.db import sqlalchemy_url
from app.platforms.demo import DemoPlatform
from app.platforms.shopify import ShopifyPlatform
from tests import shopify_fixtures as fx
from tests.test_store_isolation import app_connection

pytestmark = pytest.mark.anyio

NOW = datetime(2027, 1, 10, 10, 0, tzinfo=UTC)
LATER = NOW + timedelta(hours=1)
SHOP = "store-a.myshopify.com"  # store A of two_stores (platform 'shopify')
DISCOUNT = [
    {"name": "current_price", "value": "117.00", "unit": "ILS"},
    {"name": "suggested_price", "value": "84.00", "unit": "ILS"},
    {"name": "discount_percent", "value": "28.2", "unit": "percent"},
]


def settings(executor_stores: str = "") -> Settings:
    return Settings(
        database_url="x", redis_url="x", app_env="test", executor_stores=executor_stores
    )


ALLOWED = settings(SHOP)


@pytest.fixture
def engine(test_db):
    return create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)


@pytest.fixture
def stores(test_db, two_stores):
    """two_stores + a demo store D (member Alice)."""
    demo = uuid4()
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.stores (id, platform, platform_store_id, name)"
            " VALUES (%s, 'demo', %s, 'Demo store (fake data)')",
            (demo, f"demo-{demo}"),
        )
        conn.execute(
            "INSERT INTO core.store_members (store_id, account_id) VALUES (%s, %s)",
            (demo, two_stores.alice),
        )
    return SimpleNamespace(**vars(two_stores), demo=demo)


def add_product(test_db, store, title, variants, platform_id=None):
    """variants: [(platform_id, price, compare_at)]. Returns (product id, [variant ids])."""
    with psycopg.connect(test_db.admin) as conn:
        product = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, %s, %s, 'ACTIVE') RETURNING id",
            (store, platform_id or f"p-{uuid4()}", title),
        ).fetchone()[0]
        ids = []
        for pid, price, compare_at in variants:
            variant = conn.execute(
                "INSERT INTO core.variants (store_id, product_id, platform_id, title, price,"
                " compare_at_price, tracked) VALUES (%s, %s, %s, 'Default Title', %s, %s, true)"
                " RETURNING id",
                (store, product, pid, price, compare_at),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO core.variant_prices (store_id, variant_id, price, compare_at_price,"
                " valid_from) VALUES (%s, %s, %s, %s, %s)",
                (store, variant, price, compare_at, NOW - timedelta(days=100)),
            )
            ids.append(variant)
    return product, ids


def add_decision(
    test_db, store, type_, reason, product=None, numbers=None, status="approved", related=None
):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.decisions (store_id, type, reason, numbers, confidence, status,"
            " decided_at, product_id, related_product_id)"
            " VALUES (%s, %s, %s, %s, 'high', %s, %s, %s, %s) RETURNING id",
            (
                store,
                type_,
                reason,
                json.dumps(numbers or []),
                status,
                None if status == "pending" else NOW,
                product,
                related,
            ),
        ).fetchone()[0]


def owner_query(test_db, query, params=()):
    with psycopg.connect(test_db.admin) as conn:
        cursor = conn.execute(query, params)
        return cursor.fetchall() if cursor.description else []


def prices(test_db, variant_ids):
    return [
        owner_query(
            test_db, "SELECT price, compare_at_price FROM core.variants WHERE id = %s", (v,)
        )[0]
        for v in variant_ids
    ]


def open_price(test_db, variant):
    return owner_query(
        test_db,
        "SELECT price, compare_at_price FROM core.variant_prices"
        " WHERE variant_id = %s AND valid_to IS NULL",
        (variant,),
    )


def action_row(test_db, action_id):
    rows = owner_query(
        test_db,
        "SELECT status, error, before, after, platform_ref FROM core.actions WHERE id = %s",
        (action_id,),
    )
    return SimpleNamespace(
        **dict(zip(["status", "error", "before", "after", "ref"], rows[0], strict=True))
    )


def events(test_db, action_id):
    rows = owner_query(
        test_db, "SELECT event FROM core.action_log WHERE action_id = %s ORDER BY id", (action_id,)
    )
    return [r[0] for r in rows]


def demo_writer(stores, engine):
    return DemoPlatform().writer(stores.demo, engine)


def fake_shopify(variants):
    """FakeShopify with product 1 holding `variants` [(n, price)]."""
    shopify = fx.FakeShopify(
        [fx.product(1)], [fx.variant(n, 1, price) for n, price in variants], []
    )

    async def token():
        return fx.TOKEN

    platform = ShopifyPlatform("id", fx.CLIENT_SECRET, "", httpx2.MockTransport(shopify.handler))
    return shopify, platform.writer(SHOP, token)


async def demo_discount(test_db, stores, engine):
    product, variants = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])
    decision = add_decision(test_db, stores.demo, "dead_stock", "discount", product, DISCOUNT)
    action = await create_action(stores.demo, decision, stores.alice, engine, NOW)
    return SimpleNamespace(product=product, variants=variants, decision=decision, action=action)


# --- the gate ---


def test_executor_allowed_demo_always_shopify_only_when_listed():
    demo = StoreRow(uuid4(), "demo", "demo-1")
    shop = StoreRow(uuid4(), "shopify", SHOP)
    assert executor_allowed(demo, settings())
    assert not executor_allowed(shop, settings())  # empty by default
    assert not executor_allowed(shop, settings("other.myshopify.com"))
    assert executor_allowed(shop, settings(f" other.myshopify.com , {SHOP.upper()} "))


def test_executor_stores_is_empty_by_default():
    assert settings().executor_stores == ""


# --- discount on the demo store ---


async def test_discount_117_becomes_84_with_compare_at_117(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)

    result = await execute(stores.demo, d.action, engine, demo_writer(stores, engine), NOW)

    assert result["status"] == "done"
    assert prices(test_db, d.variants) == [(Decimal("84.00"), Decimal("117.00"))]
    row = action_row(test_db, d.action)
    assert (row.status, row.error) == ("done", None)
    assert row.before["variants"][0] | {"variant_id": None} == {
        "variant_id": None,
        "platform_id": "dv-1",
        "price": "117.00",
        "compare_at_price": None,
    }
    assert row.after["variants"][0]["price"] == "84.00"
    assert row.after["variants"][0]["compare_at_price"] == "117.00"
    assert events(test_db, d.action) == ["created", "snapshot", "write", "read_back", "done"]
    # Our copy's price history moves with it, so the Profit screen is not stale.
    assert open_price(test_db, d.variants[0]) == [(Decimal("84.00"), Decimal("117.00"))]


async def test_undo_puts_117_and_an_empty_compare_at_back_exactly(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)
    writer = demo_writer(stores, engine)
    await execute(stores.demo, d.action, engine, writer, NOW)

    result = await undo(stores.demo, d.action, stores.alice, engine, writer, LATER)

    assert result["status"] == "undone"
    assert prices(test_db, d.variants) == [(Decimal("117.00"), None)]
    assert open_price(test_db, d.variants[0]) == [(Decimal("117.00"), None)]
    assert action_row(test_db, d.action).status == "undone"
    assert events(test_db, d.action)[-3:] == ["undo_check", "undo_write", "undone"]
    assert owner_query(
        test_db, "SELECT undone_by, undone_at FROM core.actions WHERE id = %s", (d.action,)
    ) == [(stores.alice, LATER)]


async def test_undo_refuses_when_the_price_changed_since_and_writes_nothing(
    test_db, stores, engine
):
    d = await demo_discount(test_db, stores, engine)
    writer = demo_writer(stores, engine)
    await execute(stores.demo, d.action, engine, writer, NOW)
    # The owner changed the price in the store afterwards.
    owner_query(test_db, "UPDATE core.variants SET price = 90 WHERE id = %s", (d.variants[0],))

    with pytest.raises(ActionRefused) as refused:
        await undo(stores.demo, d.action, stores.alice, engine, writer, LATER)

    assert refused.value.code == "changed_since"
    assert refused.value.status == 409
    assert prices(test_db, d.variants) == [(Decimal("90.00"), Decimal("117.00"))]
    assert action_row(test_db, d.action).status == "done"  # still undoable once it matches
    assert events(test_db, d.action)[-1] == "undo_refused"


async def test_a_changed_compare_at_alone_also_refuses_undo(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)
    writer = demo_writer(stores, engine)
    await execute(stores.demo, d.action, engine, writer, NOW)
    owner_query(
        test_db, "UPDATE core.variants SET compare_at_price = NULL WHERE id = %s", (d.variants[0],)
    )
    with pytest.raises(ActionRefused, match="changed_since"):
        await undo(stores.demo, d.action, stores.alice, engine, writer, LATER)
    assert prices(test_db, d.variants) == [(Decimal("84.00"), None)]


async def test_undo_of_an_undone_action_is_refused(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)
    writer = demo_writer(stores, engine)
    await execute(stores.demo, d.action, engine, writer, NOW)
    await undo(stores.demo, d.action, stores.alice, engine, writer, LATER)

    with pytest.raises(ActionRefused) as refused:
        await undo(stores.demo, d.action, stores.alice, engine, writer, LATER)

    assert (refused.value.code, refused.value.status) == ("action_not_done", 409)
    assert prices(test_db, d.variants) == [(Decimal("117.00"), None)]


async def test_an_action_runs_only_once(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)
    writer = demo_writer(stores, engine)
    await execute(stores.demo, d.action, engine, writer, NOW)
    logged = events(test_db, d.action)

    with pytest.raises(ActionRefused, match="action_not_planned"):
        await execute(stores.demo, d.action, engine, writer, LATER)

    assert events(test_db, d.action) == logged
    # And a second action for the same decision cannot even be created.
    assert await create_action(stores.demo, d.decision, stores.alice, engine, NOW) is None


@pytest.mark.parametrize("status", ["pending", "rejected"])
async def test_the_executor_never_runs_for_a_decision_that_is_not_approved(
    test_db, stores, engine, status
):
    product, variants = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])
    decision = add_decision(test_db, stores.demo, "dead_stock", "discount", product, DISCOUNT)
    action = await create_action(stores.demo, decision, stores.alice, engine, NOW)
    decided_at = None if status == "pending" else NOW
    owner_query(
        test_db,
        "UPDATE core.decisions SET status = %s, decided_at = %s WHERE id = %s",
        (status, decided_at, decision),
    )

    with pytest.raises(ActionRefused) as refused:
        await execute(stores.demo, action, engine, demo_writer(stores, engine), NOW)

    assert (refused.value.code, refused.value.status) == ("decision_not_approved", 409)
    assert prices(test_db, variants) == [(Decimal("117.00"), None)]


async def test_no_action_is_created_for_a_pending_decision(test_db, stores, engine):
    product, _ = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])
    decision = add_decision(
        test_db, stores.demo, "dead_stock", "discount", product, DISCOUNT, status="pending"
    )
    assert await create_action(stores.demo, decision, stores.alice, engine, NOW) is None
    assert owner_query(test_db, "SELECT count(*) FROM core.actions") == [(0,)]


async def test_two_variants_at_117_and_99_get_no_discount_action(test_db, stores, engine):
    product, variants = add_product(
        test_db, stores.demo, "מטריה", [("dv-1", "117.00", None), ("dv-2", "99.00", None)]
    )
    decision = add_decision(test_db, stores.demo, "dead_stock", "discount", product, DISCOUNT)

    result = await carry_out(
        stores.demo, decision, stores.alice, engine, lambda s, e: demo_writer(stores, e), NOW
    )

    assert result is None
    assert prices(test_db, variants) == [(Decimal("117.00"), None), (Decimal("99.00"), None)]


async def test_a_price_changed_on_the_platform_since_the_decision_writes_nothing(
    test_db, stores, engine
):
    """Our copy says 117.00, but the store itself has 120.00 now: no guess, no change."""
    shopify, writer = fake_shopify([(10, "120.00")])
    product, variants = add_product(
        test_db, stores.store_a, "מטריה", [("gid://shopify/ProductVariant/10", "117.00", None)],
        platform_id="gid://shopify/Product/1",
    )  # fmt: skip
    decision = add_decision(test_db, stores.store_a, "dead_stock", "discount", product, DISCOUNT)
    action = await create_action(stores.store_a, decision, stores.alice, engine, NOW)

    result = await execute(stores.store_a, action, engine, writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "price_changed")
    assert not any("mutation" in r["query"] for r in shopify.requests)
    assert shopify.variants[0]["price"] == "120.00"


# --- Shopify ---


async def shopify_discount(test_db, stores, engine, variants):
    shopify, writer = fake_shopify(variants)
    product, ids = add_product(
        test_db,
        stores.store_a,
        "מטריה",
        [(f"gid://shopify/ProductVariant/{n}", price, None) for n, price in variants],
        platform_id="gid://shopify/Product/1",
    )
    decision = add_decision(test_db, stores.store_a, "dead_stock", "discount", product, DISCOUNT)
    action = await create_action(stores.store_a, decision, stores.alice, engine, NOW)
    return SimpleNamespace(shopify=shopify, writer=writer, variants=ids, action=action)


async def test_shopify_store_not_in_executor_stores_is_refused(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])

    result = await execute(stores.store_a, s.action, engine, s.writer, NOW, settings())

    assert (result["status"], result["error"]) == ("failed", "executor_disabled")
    assert s.shopify.requests == []  # not even a read
    assert events(test_db, s.action) == ["created", "failed"]


async def test_shopify_discount_and_undo(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])

    result = await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)

    assert result["status"] == "done"
    node = s.shopify.variants[0]
    assert (node["price"], node["compareAtPrice"]) == ("84.00", "117.00")
    update = next(r for r in s.shopify.requests if "mutation VariantsUpdate" in r["query"])
    assert update["variables"] == {
        "productId": "gid://shopify/Product/1",
        "variants": [
            {"id": "gid://shopify/ProductVariant/10", "price": "84.00", "compareAtPrice": "117.00"}
        ],
    }
    # Our copy follows (core.variants + price history).
    assert prices(test_db, s.variants) == [(Decimal("84.00"), Decimal("117.00"))]

    await undo(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert (node["price"], node["compareAtPrice"]) == ("117.00", None)
    assert prices(test_db, s.variants) == [(Decimal("117.00"), None)]


async def test_shopify_price_changed_in_shopify_after_our_change_refuses_undo(
    test_db, stores, engine
):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    s.shopify.variants[0]["price"] = "79.00"  # the owner changed it in Shopify
    writes = s.shopify.updates

    with pytest.raises(ActionRefused, match="changed_since"):
        await undo(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert s.shopify.updates == writes  # nothing written
    assert s.shopify.variants[0]["price"] == "79.00"


async def test_second_of_three_writes_fails_first_is_restored(test_db, stores, engine):
    s = await shopify_discount(
        test_db, stores, engine, [(10, "117.00"), (11, "117.00"), (12, "117.00")]
    )
    s.shopify.fail_updates = {2}

    result = await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)

    assert (result["status"], result["error"]) == ("failed", "write_failed")
    assert [(v["price"], v["compareAtPrice"]) for v in s.shopify.variants] == [
        ("117.00", None),  # changed, then put back to `before`
        ("117.00", None),  # the refused one
        ("117.00", None),  # never touched
    ]
    assert s.shopify.updates == 3  # write 1, write 2 (refused), restore 1
    assert events(test_db, s.action) == [
        "created",
        "snapshot",
        "write",
        "write_failed",
        "restored",
        "failed",
    ]
    # Nothing changed, so our copy is left as it was.
    assert prices(test_db, s.variants) == [(Decimal("117.00"), None)] * 3


async def test_undo_that_fails_half_way_sets_the_store_back_to_after(test_db, stores, engine):
    """Two variants: undo puts the first back to 117.00, the second write fails ->
    the first is set to 84.00 / 117.00 again, the action stays 'done' (undo can be tried again).
    Writes: 1-2 the discount, 3 undo of the first, 4 refused, 5 the first back to `after`."""
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00"), (11, "117.00")])
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    s.shopify.fail_updates = {4}

    with pytest.raises(ActionRefused) as refused:
        await undo(stores.store_a, s.action, stores.alice, engine, s.writer, LATER, ALLOWED)

    assert (refused.value.code, refused.value.status) == ("undo_failed", 502)
    assert [(v["price"], v["compareAtPrice"]) for v in s.shopify.variants] == [
        ("84.00", "117.00"),
        ("84.00", "117.00"),
    ]
    assert action_row(test_db, s.action).status == "done"
    assert events(test_db, s.action)[-4:] == [
        "undo_write",
        "undo_write_failed",
        "redone",
        "undo_refused",
    ]
    # Our copy still says what the store has.
    assert prices(test_db, s.variants) == [(Decimal("84.00"), Decimal("117.00"))] * 2


async def test_the_token_is_never_in_the_log(test_db, stores, engine):
    s = await shopify_discount(test_db, stores, engine, [(10, "117.00"), (11, "117.00")])
    s.shopify.fail_updates = {2}
    await execute(stores.store_a, s.action, engine, s.writer, NOW, ALLOWED)
    logged = owner_query(test_db, "SELECT details::text FROM core.action_log")
    assert logged and all(fx.TOKEN not in row[0] for row in logged)


# --- bundles ---


async def demo_bundle(test_db, stores, engine):
    a, _ = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])
    b, _ = add_product(test_db, stores.demo, "חולצת קיץ", [("dv-2", "39.90", None)])
    numbers = [{"name": "bundle_price", "value": "126.00", "unit": "ILS"}]
    decision = add_decision(test_db, stores.demo, "dead_stock", "bundle", a, numbers, related=b)
    return await create_action(stores.demo, decision, stores.alice, engine, NOW)


async def test_demo_bundle_is_a_tagged_product_and_undo_deletes_exactly_it(test_db, stores, engine):
    action = await demo_bundle(test_db, stores, engine)
    writer = demo_writer(stores, engine)

    result = await execute(stores.demo, action, engine, writer, NOW)

    assert result["status"] == "done"
    rows = owner_query(
        test_db,
        "SELECT p.title, p.tags, v.price, v.tracked FROM core.products p"
        " JOIN core.variants v ON v.product_id = p.id WHERE 'aiaxon-bundle' = ANY(p.tags)",
    )
    assert rows == [("מטריה + חולצת קיץ", ["aiaxon-bundle"], Decimal("126.00"), False)]
    assert action_row(test_db, action).ref.startswith("demo-bundle-")

    await undo(stores.demo, action, stores.alice, engine, writer, LATER)

    titles = owner_query(test_db, "SELECT title FROM core.products ORDER BY title")
    assert titles == [("חולצת קיץ",), ("מטריה",)]  # the two products stay
    assert action_row(test_db, action).status == "undone"


async def test_bundle_with_a_changed_price_is_not_deleted(test_db, stores, engine):
    action = await demo_bundle(test_db, stores, engine)
    writer = demo_writer(stores, engine)
    await execute(stores.demo, action, engine, writer, NOW)
    owner_query(
        test_db,
        "UPDATE core.variants SET price = 110 WHERE platform_id LIKE 'demo-bundle-variant-%%'",
    )

    with pytest.raises(ActionRefused, match="changed_since"):
        await undo(stores.demo, action, stores.alice, engine, writer, LATER)

    assert len(owner_query(test_db, "SELECT 1 FROM core.products")) == 3


async def test_shopify_bundle_create_and_undo(test_db, stores, engine):
    shopify, writer = fake_shopify([(10, "117.00")])
    a, _ = add_product(
        test_db, stores.store_a, "מטריה", [("gid://shopify/ProductVariant/10", "117.00", None)],
        platform_id="gid://shopify/Product/1",
    )  # fmt: skip
    b, _ = add_product(
        test_db, stores.store_a, "חולצת קיץ", [("gid://shopify/ProductVariant/20", "39.90", None)],
        platform_id="gid://shopify/Product/2",
    )  # fmt: skip
    numbers = [{"name": "bundle_price", "value": "126.00", "unit": "ILS"}]
    decision = add_decision(test_db, stores.store_a, "dead_stock", "bundle", a, numbers, related=b)
    action = await create_action(stores.store_a, decision, stores.alice, engine, NOW)

    result = await execute(stores.store_a, action, engine, writer, NOW, ALLOWED)

    assert result["status"] == "done"
    [made] = shopify.created
    assert (made["status"], made["tags"]) == ("ACTIVE", ["aiaxon-bundle"])
    assert made["variants"]["nodes"][0]["price"] == "126.00"
    assert made["variants"]["nodes"][0]["inventoryItem"]["tracked"] is False
    assert action_row(test_db, action).ref == made["id"]

    await undo(stores.store_a, action, stores.alice, engine, writer, LATER, ALLOWED)

    assert shopify.created == []
    assert "mutation BundleDelete" in shopify.requests[-1]["query"]


# --- ask the owner ---


async def test_reorder_asks_the_owner_and_changes_nothing(test_db, stores, engine):
    decision = add_decision(test_db, stores.demo, "reorder", None)

    result = await carry_out(
        stores.demo, decision, stores.alice, engine, lambda s, e: demo_writer(stores, e), NOW
    )

    assert (result["kind"], result["status"]) == ("ask_owner", "waiting_owner")
    with pytest.raises(ActionRefused, match="action_not_undoable"):
        await undo(
            stores.demo, result["id"], stores.alice, engine, demo_writer(stores, engine), NOW
        )


# --- store data, the log ---


async def test_load_store(stores, engine):
    store = await load_store(stores.demo, engine)
    assert (store.platform, store.platform_store_id) == ("demo", f"demo-{stores.demo}")


async def test_store_a_cannot_read_store_b_actions_or_log(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)  # demo store D (Alice)
    with app_connection(test_db, store_id=stores.store_b) as conn:
        assert conn.execute("SELECT * FROM core.actions").fetchall() == []
        assert conn.execute("SELECT * FROM core.action_log").fetchall() == []
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.action_log (store_id, action_id, event) VALUES (%s, %s, 'x')",
                (stores.demo, d.action),
            )
        conn.rollback()
    with app_connection(test_db, store_id=stores.demo) as conn:
        assert len(conn.execute("SELECT * FROM core.actions").fetchall()) == 1


async def test_the_log_is_append_only_for_the_api(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)
    for statement in (
        "UPDATE core.action_log SET event = 'x'",
        "DELETE FROM core.action_log",
        "DELETE FROM core.actions",
    ):
        with app_connection(test_db, store_id=stores.demo) as conn:
            with pytest.raises(InsufficientPrivilege):
                conn.execute(statement)
            conn.rollback()
    assert events(test_db, d.action) == ["created"]


async def test_one_action_per_decision_in_the_database(test_db, stores, engine):
    d = await demo_discount(test_db, stores, engine)
    with pytest.raises(UniqueViolation):
        owner_query(
            test_db,
            "INSERT INTO core.actions (store_id, decision_id, kind, status)"
            " VALUES (%s, %s, 'discount', 'planned')",
            (stores.demo, d.decision),
        )
