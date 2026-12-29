"""The dead-stock decisions job (M-3.4) on a real database (aiaxon_test, the API's role,
so Row-Level Security is on). Rows are inserted as the owner.

NOW = 2027-01-10 10:00 UTC (12:00 in Jerusalem), so today is 2027-01-10. VAT 18%
(core.vat_rates, from 2025-01-01). Settings: the defaults (dead after 60 days,
minimum margin 15%, at most 30% off). Numbers calculated by hand in each comment.
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url
from app.deadstock.decisions_job import refresh_dead_stock_decisions
from app.jobs import DEAD_STOCK_DECISIONS
from app.llm.fake import DraftLLM, FakeLLM
from app.worker import (
    WorkerSettings,
    dead_stock_decisions_all_stores,
    dead_stock_decisions_store,
)
from tests.test_forecast_job import FakeRedis

NOW = datetime(2027, 1, 10, 10, 0, tzinfo=UTC)
TODAY = date(2027, 1, 10)
LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)


class Catalogue:
    def __init__(self, conn, store_id):
        self.conn, self.store_id = conn, store_id

    def product(self, title, product_type="", created=LONG_AGO):
        return self.conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, product_type, status,"
            " platform_created_at) VALUES (%s, %s, %s, %s, 'ACTIVE', %s) RETURNING id",
            (self.store_id, f"p-{uuid4()}", title, product_type, created),
        ).fetchone()[0]

    def variant(self, product, price, cost, stock):
        variant = self.conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, %s, 'Default Title', %s, true) RETURNING id",
            (self.store_id, product, f"v-{uuid4()}", price),
        ).fetchone()[0]
        self.conn.execute(
            "INSERT INTO core.stock_levels"
            " (store_id, variant_id, location_platform_id, location_name, available)"
            " VALUES (%s, %s, 'loc', 'Shop', %s)",
            (self.store_id, variant, stock),
        )
        if cost is not None:
            self.conn.execute(
                "INSERT INTO core.variant_costs (store_id, variant_id, cost, source)"
                " VALUES (%s, %s, %s, 'manual')",
                (self.store_id, variant, cost),
            )
        return variant

    def sold(self, product, variant, day, units):
        self.conn.execute(
            "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day,"
            " units_sold, orders, net_sales, units_returned, returns_value,"
            " stock_status, store_closed)"
            " VALUES (%s, %s, %s, %s, %s, 1, 0, 0, 0, 'in_stock', false)",
            (self.store_id, variant, product, day, units),
        )


@pytest.fixture
async def shop(test_db, two_stores):
    """Store A: a lamp to discount, a phone case to bundle with a charger, a vase with
    no cost, a mug that sells. Store B: a dead product of its own."""
    with psycopg.connect(test_db.admin) as conn:
        a = Catalogue(conn, two_stores.store_a)
        lamp = a.product("Lamp")
        lamp_v = a.variant(lamp, "117", "60", 3)
        a.sold(lamp, lamp_v, TODAY - timedelta(days=61), 1)  # last sale 61 days ago

        case = a.product("Phone case", "phone")
        case_v = a.variant(case, "49", "35", 8)  # never sold, known since 2026-01-01

        charger = a.product("Charger", "phone")
        charger_v = a.variant(charger, "99", "40", 10)
        for n in range(1, 13):  # 12 sold in the last 30 days
            a.sold(charger, charger_v, TODAY - timedelta(days=n), 1)

        vase = a.product("Vase")
        vase_v = a.variant(vase, "200", None, 4)  # no cost: never a decision
        a.sold(vase, vase_v, TODAY - timedelta(days=300), 1)

        mug = a.product("Mug")
        mug_v = a.variant(mug, "30", "10", 20)
        a.sold(mug, mug_v, TODAY - timedelta(days=2), 3)

        b = Catalogue(conn, two_stores.store_b)
        b_lamp = b.product("B lamp")
        b.variant(b_lamp, "117", "60", 3)
    two_stores.lamp, two_stores.case, two_stores.charger = lamp, case, charger
    two_stores.vase, two_stores.case_v, two_stores.b_lamp = vase, case_v, b_lamp
    two_stores.engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield two_stores
    await two_stores.engine.dispose()


async def run(shop, store=None, llm=None, now=NOW):
    return await refresh_dead_stock_decisions(
        store or shop.store_a, shop.engine, llm or DraftLLM(), now
    )


def dead(test_db, store_id):
    """{(product_id, reason, status): row} of one store's dead-stock decisions."""
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute(
            "SELECT id, related_product_id, variant_id, numbers, confidence, explanation,"
            " product_id, reason, status FROM core.decisions"
            " WHERE store_id = %s AND type = 'dead_stock'",
            (store_id,),
        ).fetchall()
    return {(r[6], r[7], r[8]): r for r in rows}


@pytest.mark.anyio
async def test_a_discount_and_a_bundle_are_created(shop, test_db):
    counts = await run(shop)
    assert (counts["created"], counts["no_explanation"]) == (2, 0)
    saved = dead(test_db, shop.store_a)
    # Only the lamp and the case: the vase has no cost, the charger and the mug sell.
    assert set(saved) == {(shop.lamp, "discount", "pending"), (shop.case, "bundle", "pending")}

    lamp = saved[(shop.lamp, "discount", "pending")]
    # floor 60 / 0.85 × 1.18 = 83.29 -> 84; 117 × 0.7 = 81.9 -> 82 -> 84 (28.2% off)
    assert lamp[3] == [
        {"name": "days_without_sale", "value": "61", "unit": "days"},
        {"name": "units_in_stock", "value": "3", "unit": "units"},
        {"name": "current_price", "value": "117.00", "unit": "ILS"},
        {"name": "cost", "value": "60.00", "unit": "ILS"},
        {"name": "lowest_sensible_price", "value": "84.00", "unit": "ILS"},
        {"name": "suggested_price", "value": "84.00", "unit": "ILS"},
        {"name": "discount_percent", "value": "28.2", "unit": "percent"},
        {"name": "min_margin", "value": "15", "unit": "percent"},
    ]
    assert (lamp[1], lamp[2], lamp[4]) == (None, None, "medium")
    assert "84.00 ₪" in lamp[5]

    case = saved[(shop.case, "bundle", "pending")]
    # never sold, first seen 2026-01-01 -> 374 days (>= 120: high).
    # case 35 + charger 40 = 75 -> floor 75 / 0.85 × 1.18 = 104.12 -> 105;
    # (49 + 99) × 0.85 = 125.8 -> 126 < 148
    assert case[1] == shop.charger
    assert [(n["name"], n["value"]) for n in case[3]] == [
        ("days_without_sale", "374"),
        ("units_in_stock", "8"),
        ("bundle_cost", "75.00"),
        ("lowest_sensible_price", "105.00"),
        ("bundle_price", "126.00"),
        ("separate_price", "148.00"),
        ("min_margin", "15"),
    ]
    assert case[4] == "high"


@pytest.mark.anyio
async def test_a_product_without_a_cost_never_gets_a_decision(shop, test_db):
    """Intent §7: no purchase cost -> no discount, no bundle, no guess."""
    await run(shop)
    assert not any(key[0] == shop.vase for key in dead(test_db, shop.store_a))


@pytest.mark.anyio
async def test_an_invented_number_means_no_explanation_but_the_decision_is_saved(shop, test_db):
    counts = await run(shop, llm=FakeLLM("אפשר להוריד ל-80 ₪."))  # 80 is not a given number
    assert (counts["created"], counts["no_explanation"]) == (2, 2)
    assert all(row[5] is None for row in dead(test_db, shop.store_a).values())


@pytest.mark.anyio
async def test_a_sale_removes_the_pending_decision_and_a_new_partner_is_refreshed(shop, test_db):
    await run(shop)
    first = dead(test_db, shop.store_a)[(shop.case, "bundle", "pending")]
    with psycopg.connect(test_db.admin) as conn:
        a = Catalogue(conn, shop.store_a)
        # The lamp sold yesterday: not dead any more.
        lamp_v = conn.execute(
            "SELECT id FROM core.variants WHERE product_id = %s", (shop.lamp,)
        ).fetchone()[0]
        a.sold(shop.lamp, lamp_v, TODAY - timedelta(days=1), 1)
        # A cable sells more than the charger: the case's partner changes.
        cable = a.product("Cable", "phone")
        cable_v = a.variant(cable, "59", "20", 30)
        for n in range(1, 21):
            a.sold(cable, cable_v, TODAY - timedelta(days=n), 1)
    counts = await run(shop)
    assert (counts["created"], counts["updated"], counts["removed"]) == (0, 1, 1)
    case = dead(test_db, shop.store_a)[(shop.case, "bundle", "pending")]
    assert case[0] == first[0] and case[1] == cable
    # 35 + 20 = 55 -> floor 55 / 0.85 × 1.18 = 76.35 -> 77; (49 + 59) × 0.85 = 91.8 -> 92
    assert {n["name"]: n["value"] for n in case[3]}["bundle_price"] == "92.00"


@pytest.mark.anyio
async def test_a_decided_one_is_not_asked_again_for_30_days(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, reason, confidence,"
            " status, decided_at) VALUES (%s, 'dead_stock', %s, 'discount', 'high',"
            " 'rejected', %s)",
            (shop.store_a, shop.lamp, NOW - timedelta(days=10)),
        )
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (1, 1)


@pytest.mark.anyio
async def test_store_a_never_reads_or_changes_store_b(shop, test_db):
    await run(shop)
    assert not any(key[0] == shop.b_lamp for key in dead(test_db, shop.store_a))
    assert dead(test_db, shop.store_b) == {}
    # B's own lamp: no sale ever, known since 2026-01-01 -> a discount of its own
    counts = await run(shop, store=shop.store_b)
    assert counts["created"] == 1 and len(dead(test_db, shop.store_a)) == 2


@pytest.mark.anyio
async def test_the_minimum_margin_setting_is_used(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.store_settings (store_id, min_margin_percent) VALUES (%s, 20)",
            (shop.store_a,),
        )
    await run(shop)
    lamp = dead(test_db, shop.store_a)[(shop.lamp, "discount", "pending")]
    # floor 60 / 0.8 × 1.18 = 88.5 -> 89
    values = {n["name"]: n["value"] for n in lamp[3]}
    assert (values["suggested_price"], values["min_margin"]) == ("89.00", "20")


# ---- a reason flip is the same question (fix round 1) -----------------------------


def raise_lamp_cost(test_db, shop):
    """Cost 99: floor 99 / 0.85 × 1.18 = 137.43 -> 138 > 117: no discount any more.
    Bundle with the charger: floor (99 + 40) / 0.85 × 1.18 = 192.96 -> 193;
    (117 + 99) × 0.85 = 183.6 -> 184 < 193 -> offer 193 < 216."""
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.variant_costs SET cost = 99 WHERE variant_id IN"
            " (SELECT id FROM core.variants WHERE product_id = %s)",
            (shop.lamp,),
        )


@pytest.mark.anyio
async def test_a_discount_that_turns_into_a_bundle_keeps_its_card(shop, test_db):
    await run(shop)
    first = dead(test_db, shop.store_a)[(shop.lamp, "discount", "pending")]
    raise_lamp_cost(test_db, shop)
    counts = await run(shop)
    assert (counts["created"], counts["updated"], counts["removed"]) == (0, 2, 0)
    saved = dead(test_db, shop.store_a)
    assert (shop.lamp, "discount", "pending") not in saved
    lamp = saved[(shop.lamp, "bundle", "pending")]
    assert (lamp[0], lamp[1]) == (first[0], shop.charger)  # same id, now with a partner
    values = {n["name"]: n["value"] for n in lamp[3]}
    assert (values["lowest_sensible_price"], values["bundle_price"]) == ("193.00", "193.00")


@pytest.mark.anyio
async def test_a_rejected_discount_is_not_asked_again_as_a_bundle(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, reason, confidence,"
            " status, decided_at) VALUES (%s, 'dead_stock', %s, 'discount', 'high',"
            " 'rejected', %s)",
            (shop.store_a, shop.lamp, NOW - timedelta(days=10)),
        )
    raise_lamp_cost(test_db, shop)  # today the lamp's suggestion would be a bundle
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (1, 1)  # only the case
    assert not any(
        key[0] == shop.lamp and key[2] == "pending" for key in dead(test_db, shop.store_a)
    )


# ---- our own bundles and seasons (Task 3.7) ---------------------------------------


@pytest.mark.anyio
async def test_our_own_bundle_is_never_a_partner_nor_dead_stock(shop, test_db):
    """A product tagged 'aiaxon-bundle' (one we made) sells more than the charger and
    is of the case's type, so without the filter it would be the case's partner; an
    unsold tagged one in stock would be dead itself. Neither happens."""
    with psycopg.connect(test_db.admin) as conn:
        a = Catalogue(conn, shop.store_a)
        tagged = []
        for title, sold in (("Case + charger", 20), ("Old bundle", 0)):
            product = a.product(title, "phone")
            conn.execute(
                "UPDATE core.products SET tags = ARRAY['aiaxon-bundle'] WHERE id = %s",
                (product,),
            )
            variant = a.variant(product, "126", "75", 30)
            for n in range(1, sold + 1):
                a.sold(product, variant, TODAY - timedelta(days=n % 28 + 1), 1)
            tagged.append(product)

    await run(shop)

    saved = dead(test_db, shop.store_a)
    bundle = saved[(shop.case, "bundle", "pending")]
    assert bundle[1] == shop.charger  # not the tagged product that sells 20
    assert not any(key[0] in tagged for key in saved)


@pytest.mark.anyio
async def test_a_seasonal_product_out_of_its_season_is_not_dead_stock(shop, test_db):
    """January: the lamp tagged 'summer' is quiet by season, not dead (no discount);
    tagged 'winter' (in season) it is dead as before."""
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.product_seasons (store_id, product_id, season, source, status)"
            " VALUES (%s, %s, 'summer', 'owner', 'confirmed')",
            (shop.store_a, shop.lamp),
        )
    await run(shop)
    assert not any(key[0] == shop.lamp for key in dead(test_db, shop.store_a))

    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.product_seasons SET season = 'winter' WHERE product_id = %s",
            (shop.lamp,),
        )
    await run(shop)
    assert (shop.lamp, "discount", "pending") in dead(test_db, shop.store_a)


# ---- the worker ----------------------------------------------------------------


def test_the_job_is_registered_and_runs_at_2_55_utc():
    assert dead_stock_decisions_store.__name__ == DEAD_STOCK_DECISIONS
    assert dead_stock_decisions_store in WorkerSettings.functions
    (nightly,) = [
        c for c in WorkerSettings.cron_jobs if c.coroutine is dead_stock_decisions_all_stores
    ]
    assert (nightly.hour, nightly.minute) == (2, 55)


@pytest.mark.anyio
async def test_the_nightly_job_queues_one_job_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await dead_stock_decisions_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(DEAD_STOCK_DECISIONS, store, f"{DEAD_STOCK_DECISIONS}:{store}")]


@pytest.mark.anyio
async def test_the_worker_job_runs_the_refresh_with_the_draft_llm(monkeypatch):
    calls = []

    async def fake_refresh(store_id, engine, llm, now):
        calls.append((str(store_id), type(llm), now.tzinfo))
        return {"created": 0}

    monkeypatch.setattr("app.worker.refresh_dead_stock_decisions", fake_refresh)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    store = "11111111-1111-1111-1111-111111111111"
    assert await dead_stock_decisions_store({}, store) == {"created": 0}
    assert calls == [(store, DraftLLM, UTC)]


@pytest.mark.anyio
@pytest.mark.parametrize("status, hidden", [("suggested", False), ("confirmed", True)])
async def test_only_a_confirmed_season_hides_a_dead_product(shop, test_db, status, hidden):
    """Phase-3 review C-1: the lamp tagged summer (out of season on 2027-01-10). Only the
    owner's confirmed tag says "quiet by nature, not dead"; an LLM suggestion never hides
    a dead product (it could be wrong, or steered by the title)."""
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.product_seasons (store_id, product_id, season, source, status)"
            " VALUES (%s, %s, 'summer', %s, %s)",
            (shop.store_a, shop.lamp, "owner" if status == "confirmed" else "llm", status),
        )
    await run(shop)
    lamp = [key for key in dead(test_db, shop.store_a) if key[0] == shop.lamp]
    assert lamp == ([] if hidden else [(shop.lamp, "discount", "pending")])


@pytest.mark.anyio
async def test_a_promise_means_no_explanation_but_the_decision_is_saved(shop, test_db):
    """Final review I-3 (types 1/3 go through app/decisions/refresh.py): "מובטח"."""
    counts = await run(shop, llm=FakeLLM("עם ההנחה המלאי יימכר, מובטח."))
    assert (counts["created"], counts["no_explanation"]) == (2, 2)
    assert all(row[5] is None for row in dead(test_db, shop.store_a).values())
