"""Purchase costs from the store's own cost field (M-1.4), through the real sync:
fake Shopify -> our adapter -> real test database.

Team decisions checked here: the first cost applies from the start (valid_from
NULL); a cost the owner typed stays until the store's cost really changes (latest
change wins); an emptied store field keeps the last known cost.
"""

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import text

from app.costs.save import set_cost
from app.db import store_session
from tests import shopify_fixtures as fx

pytestmark = pytest.mark.anyio

UMBRELLA = "gid://shopify/ProductVariant/10"


def history(test_db, platform_id=UMBRELLA):
    """The variant's cost rows, oldest first: (cost, source, valid_from, valid_to)."""
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT c.cost, c.source, c.valid_from, c.valid_to FROM core.variant_costs c"
            " JOIN core.variants v ON v.id = c.variant_id WHERE v.platform_id = %s"
            " ORDER BY c.created_at, c.valid_from NULLS FIRST",
            (platform_id,),
        ).fetchall()


async def type_cost(s, cost, now):
    """The owner types a cost in AIAxon (what PUT /costs does)."""
    async with store_session(s.store_id, s.engine) as conn:
        variant_id = await conn.scalar(
            text("SELECT id FROM core.variants WHERE platform_id = :pid"), {"pid": UMBRELLA}
        )
        await set_cost(conn, s.store_id, variant_id, Decimal(cost), "manual", s.account, now)


async def test_first_sync_saves_the_store_cost_from_the_start(fake_store, test_db):
    fake_store.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await fake_store.run()
    assert history(test_db) == [(Decimal("22.5000"), "store", None, None)]
    # The shirt has no cost in the store: no row, it shows as missing.
    assert history(test_db, "gid://shopify/ProductVariant/20") == []


async def test_syncing_again_with_the_same_cost_adds_nothing(fake_store, test_db):
    fake_store.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await fake_store.run()
    await fake_store.run(now=fake_store.now + timedelta(hours=1))
    assert len(history(test_db)) == 1


async def test_a_typed_cost_stays_while_the_store_cost_does_not_change(fake_store, test_db):
    s = fake_store
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run()
    typed_at = s.now + timedelta(hours=1)
    await type_cost(s, "25.00", typed_at)
    await s.run(now=s.now + timedelta(hours=2))  # the store still says 22.50
    assert history(test_db) == [
        (Decimal("22.5000"), "store", None, typed_at),
        (Decimal("25.0000"), "manual", typed_at, None),
    ]


async def test_a_changed_store_cost_wins_over_an_older_typed_cost(fake_store, test_db):
    s = fake_store
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run()
    typed_at = s.now + timedelta(hours=1)
    await type_cost(s, "25.00", typed_at)
    changed_at = s.now + timedelta(days=1)
    s.shopify.variants[0] = fx.variant(10, 1, cost="27.00")  # the owner changed it in Shopify
    await s.run(now=changed_at)
    assert history(test_db) == [
        (Decimal("22.5000"), "store", None, typed_at),
        (Decimal("25.0000"), "manual", typed_at, changed_at),
        (Decimal("27.0000"), "store", changed_at, None),
    ]


async def test_a_store_cost_change_closes_the_old_row(fake_store, test_db):
    s = fake_store
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run()
    later = s.now + timedelta(days=3)
    s.shopify.variants[0] = fx.variant(10, 1, cost="24.00")
    await s.run(now=later)
    assert history(test_db) == [
        (Decimal("22.5000"), "store", None, later),
        (Decimal("24.0000"), "store", later, None),
    ]


async def test_an_emptied_store_cost_keeps_the_last_known_cost(fake_store, test_db):
    s = fake_store
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run()
    s.shopify.variants[0] = fx.variant(10, 1, cost=None)
    await s.run(now=s.now + timedelta(days=1))
    assert history(test_db) == [(Decimal("22.5000"), "store", None, None)]


async def test_the_same_store_cost_coming_back_does_not_replace_a_typed_cost(fake_store, test_db):
    # 22.50 -> emptied in the store -> owner types 25 -> 22.50 again in the store.
    # The store's cost never really changed, so the owner's 25 stays.
    s = fake_store
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run()
    s.shopify.variants[0] = fx.variant(10, 1, cost=None)
    await s.run(now=s.now + timedelta(hours=1))
    typed_at = s.now + timedelta(hours=2)
    await type_cost(s, "25.00", typed_at)
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run(now=s.now + timedelta(hours=3))
    assert history(test_db) == [
        (Decimal("22.5000"), "store", None, typed_at),
        (Decimal("25.0000"), "manual", typed_at, None),
    ]


async def test_no_store_cost_means_no_row(fake_store, test_db):
    await fake_store.run()  # the fixture variants have no cost
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT count(*) FROM core.variant_costs").fetchone() == (0,)


async def test_a_store_cost_equal_to_the_typed_one_adds_no_row(fake_store, test_db):
    s = fake_store
    await s.run()  # no cost in the store yet
    typed_at = s.now + timedelta(hours=1)
    await type_cost(s, "30", typed_at)
    s.shopify.variants[0] = fx.variant(10, 1, cost="30.00")  # the store now says the same
    await s.run(now=s.now + timedelta(hours=2))
    assert history(test_db) == [(Decimal("30.0000"), "manual", None, None)]


async def test_a_sync_that_started_before_a_typed_cost_does_not_break_the_history(
    fake_store, test_db
):
    # The sync started at 10:00; the owner typed a cost at 10:03 while it ran; at 10:05
    # the sync reaches the variant with a changed store cost, still dated 10:00.
    s = fake_store
    s.shopify.variants[0] = fx.variant(10, 1, cost="22.50")
    await s.run()
    sync_start = s.now + timedelta(hours=1)
    typed_at = sync_start + timedelta(minutes=3)
    await type_cost(s, "25.00", typed_at)
    s.shopify.variants[0] = fx.variant(10, 1, cost="27.00")
    await s.run(now=sync_start)  # no crash, no row that ends before it starts
    assert history(test_db) == [
        (Decimal("22.5000"), "store", None, typed_at),
        (Decimal("25.0000"), "manual", typed_at, typed_at),
        (Decimal("27.0000"), "store", typed_at, None),
    ]


async def test_set_cost_refuses_a_variant_of_another_store(fake_store, test_db):
    s = fake_store
    await s.run()
    async with store_session(s.store_id, s.engine) as conn:
        variant_id = await conn.scalar(
            text("SELECT id FROM core.variants WHERE platform_id = :pid"), {"pid": UMBRELLA}
        )
    # Another store's session cannot see this variant, so nothing may be saved for it.
    other_store = uuid4()
    with pytest.raises(LookupError):
        async with store_session(other_store, s.engine) as conn:
            await set_cost(conn, other_store, variant_id, Decimal("5"), "manual", None, s.now)
    assert len(history(test_db)) == 0
