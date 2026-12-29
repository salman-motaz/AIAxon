"""The promote decisions job (M-4.1) on a real database (aiaxon_test, the API's role, so
Row-Level Security is on). Rows are inserted as the owner.

NOW = 2026-12-29 10:00 UTC (12:00 in Jerusalem), so today is 2026-12-29. VAT 18%.
Settings: the defaults (minimum margin 15% -> the promote line is 20%).

Store A (hand numbers):
  mug       59.00, cost 20, 70 in stock, 2 a day (forecast and the last 56 days):
            59 - 9.00 VAT = 50.00 - 20 = 30.00 a unit, margin 60.0%; 70 / 2 = 35.0 days
            -> promoted
  charger   99.00, cost 40, 20 in stock, 2 a day -> 10 days of cover: about to run out
  cable     29.00, cost 22.50 -> 24.58 - 22.50 = 2.08, 8.5%: tiny margin
  vase      200.00, no cost -> never
  swimsuit  129.00, cost 50, summer: out of season in December
Store B: a good product of its own (never touched by store A's run).
"""

from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url
from app.jobs import PROMOTE_DECISIONS
from app.llm.fake import DraftLLM, FakeLLM
from app.promote.ad_text import promise_words_in
from app.promote.decisions_job import refresh_promote_decisions
from app.worker import WorkerSettings, promote_decisions_all_stores, promote_decisions_store
from tests.test_dead_stock_decisions_job import Catalogue
from tests.test_forecast_job import FakeRedis

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
TODAY = date(2026, 12, 29)


class Shop(Catalogue):
    def selling(self, title, price, cost, stock, per_day, season="all_year", days=56):
        """A product sold `per_day` units every day for `days` days, with a forecast of
        `per_day` for the next 28 days and a season tag."""
        product = self.product(title)
        variant = self.variant(product, price, cost, stock)
        for n in range(1, days + 1):
            self.sold(product, variant, TODAY - timedelta(days=n), per_day)
        for n in range(28):
            self.conn.execute(
                "INSERT INTO mart.forecasts (store_id, variant_id, product_id, made_on, day,"
                " units, method, reason) VALUES (%s, %s, %s, %s, %s, %s, 'average_28',"
                " 'little_store_history')",
                (self.store_id, variant, product, TODAY, TODAY + timedelta(days=n), per_day),
            )
        if season:
            self.conn.execute(
                "INSERT INTO core.product_seasons (store_id, product_id, season, source, status)"
                " VALUES (%s, %s, %s, 'owner', 'confirmed')",
                (self.store_id, product, season),
            )
        return product, variant


@pytest.fixture
async def shop(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        a = Shop(conn, two_stores.store_a)
        two_stores.mug, two_stores.mug_v = a.selling("Mug", "59", "20", 70, 2)
        two_stores.charger, _ = a.selling("Charger", "99", "40", 20, 2)
        two_stores.cable, _ = a.selling("Cable", "29", "22.50", 200, 2)
        two_stores.vase, _ = a.selling("Vase", "200", None, 50, 1)
        two_stores.swimsuit, _ = a.selling("Swimsuit", "129", "50", 60, 1, season="summer")
        b = Shop(conn, two_stores.store_b)
        two_stores.b_mug, _ = b.selling("B mug", "59", "20", 70, 2)
    two_stores.engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield two_stores
    await two_stores.engine.dispose()


async def run(shop, store=None, llm=None, now=NOW):
    return await refresh_promote_decisions(
        store or shop.store_a, shop.engine, llm or DraftLLM(), now
    )


def promoted(test_db, store_id):
    """{product_id: (numbers, confidence, explanation, status, reason, id)}."""
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute(
            "SELECT product_id, numbers, confidence, explanation, status, reason, id,"
            " variant_id FROM core.decisions WHERE store_id = %s AND type = 'promote'",
            (store_id,),
        ).fetchall()
    return {r[0]: r[1:] for r in rows}


@pytest.mark.anyio
async def test_only_the_product_with_margin_stock_and_season_is_promoted(shop, test_db):
    counts = await run(shop)
    assert (counts["created"], counts["no_explanation"]) == (1, 0)
    saved = promoted(test_db, shop.store_a)
    # Not the charger (runs out), the cable (8.5%), the vase (no cost), the swimsuit (summer).
    assert set(saved) == {shop.mug}
    numbers, confidence, explanation, status, reason, _, variant = saved[shop.mug]
    assert numbers == [
        {"name": "profit_per_unit", "value": "30.00", "unit": "ILS"},
        {"name": "margin", "value": "60.0", "unit": "percent"},
        {"name": "units_in_stock", "value": "70", "unit": "units"},
        {"name": "days_of_cover", "value": "35.0", "unit": "days"},
        {"name": "units_sold_30d", "value": "60", "unit": "units"},
    ]
    assert (confidence, status, reason, variant) == ("medium", "pending", "promote", None)
    assert "30.00 ₪" in explanation and promise_words_in(explanation) == []


@pytest.mark.anyio
async def test_a_promise_in_the_explanation_means_no_explanation(shop, test_db):
    """Intent §10: "this ad will earn you 600₪" is never shown, even with right numbers."""
    counts = await run(shop, llm=FakeLLM("הרווח מובטח: 30.00 ₪ ליחידה."))
    assert (counts["created"], counts["no_explanation"]) == (1, 1)
    assert promoted(test_db, shop.store_a)[shop.mug][2] is None


@pytest.mark.anyio
async def test_an_invented_number_means_no_explanation(shop, test_db):
    counts = await run(shop, llm=FakeLLM("פרסום יביא 600 ₪."))
    assert counts["no_explanation"] == 1
    assert promoted(test_db, shop.store_a)[shop.mug][2] is None


@pytest.mark.anyio
async def test_when_the_stock_runs_low_the_pending_decision_is_removed(shop, test_db):
    await run(shop)
    first_id = promoted(test_db, shop.store_a)[shop.mug][5]
    assert (await run(shop))["updated"] == 1
    assert promoted(test_db, shop.store_a)[shop.mug][5] == first_id  # same card
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.stock_levels SET available = 20 WHERE variant_id = %s", (shop.mug_v,)
        )
    counts = await run(shop)  # 20 / 2 = 10 days: about to run out
    assert counts["removed"] == 1
    assert promoted(test_db, shop.store_a) == {}


@pytest.mark.anyio
async def test_unknown_stock_is_never_plenty(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("DELETE FROM core.stock_levels WHERE variant_id = %s", (shop.mug_v,))
    await run(shop)
    assert promoted(test_db, shop.store_a) == {}


@pytest.mark.anyio
async def test_a_decision_the_owner_rejected_is_not_asked_again_for_30_days(shop, test_db):
    await run(shop)
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.decisions SET status = 'rejected', decided_at = %s"
            " WHERE store_id = %s AND type = 'promote'",
            (NOW - timedelta(days=29), shop.store_a),
        )
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (0, 1)


@pytest.mark.anyio
async def test_store_a_never_reads_or_changes_store_b(shop, test_db):
    await run(shop, store=shop.store_b)
    b_before = promoted(test_db, shop.store_b)
    assert set(b_before) == {shop.b_mug}
    await run(shop)
    assert set(promoted(test_db, shop.store_a)) == {shop.mug}
    assert promoted(test_db, shop.store_b) == b_before


# ---- the worker ----------------------------------------------------------------


def test_the_job_is_registered_and_runs_at_3_00_utc():
    assert promote_decisions_store.__name__ == PROMOTE_DECISIONS
    assert promote_decisions_store in WorkerSettings.functions
    (nightly,) = [
        c for c in WorkerSettings.cron_jobs if c.coroutine is promote_decisions_all_stores
    ]
    assert (nightly.hour, nightly.minute) == (3, 0)


@pytest.mark.anyio
async def test_the_nightly_job_queues_one_job_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await promote_decisions_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(PROMOTE_DECISIONS, store, f"{PROMOTE_DECISIONS}:{store}")]


@pytest.mark.anyio
async def test_the_worker_job_runs_the_refresh_with_the_draft_llm(monkeypatch):
    calls = []

    async def fake_refresh(store_id, engine, llm, now):
        calls.append((str(store_id), type(llm), now.tzinfo))
        return {"created": 0}

    monkeypatch.setattr("app.worker.refresh_promote_decisions", fake_refresh)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    store = "11111111-1111-1111-1111-111111111111"
    assert await promote_decisions_store({}, store) == {"created": 0}
    assert calls == [(store, DraftLLM, UTC)]


@pytest.mark.anyio
async def test_only_a_season_the_owner_confirmed_can_be_promoted(shop, test_db):
    """Phase-3 review C-1: the mug's all_year tag only SUGGESTED by the LLM -> not
    promoted (season_unknown); confirmed again -> promoted."""
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.product_seasons SET status = 'suggested', source = 'llm'"
            " WHERE product_id = %s",
            (shop.mug,),
        )
    await run(shop)
    assert promoted(test_db, shop.store_a) == {}
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.product_seasons SET status = 'confirmed', source = 'owner'"
            " WHERE product_id = %s",
            (shop.mug,),
        )
    await run(shop)
    assert set(promoted(test_db, shop.store_a)) == {shop.mug}


@pytest.mark.anyio
async def test_a_sold_out_size_does_not_hide_a_falling_size(shop, test_db):
    """Fix round 1 (I2). Shirt size M: 100 in stock, sold 4 a day, then 2 a day for the
    last 28 days (2 <= 0.7 x 4: falling). Size S: 0 in stock, out of stock every day,
    never sold. Before the fix S made every product-day unusable -> trend unknown ->
    promoted; now S is left out and the shirt is falling -> not promoted."""
    with psycopg.connect(test_db.admin) as conn:
        a = Shop(conn, shop.store_a)
        shirt, m = a.selling("Shirt", "117", "40", 100, 0, days=0)
        for n in range(1, 57):
            a.sold(shirt, m, TODAY - timedelta(days=n), 2 if n <= 28 else 4)
        conn.execute("UPDATE mart.forecasts SET units = 2 WHERE variant_id = %s", (m,))
        s = a.variant(shirt, "117", "40", 0)
        for n in range(1, 57):
            conn.execute(
                "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day,"
                " units_sold, orders, net_sales, units_returned, returns_value,"
                " stock_status, store_closed)"
                " VALUES (%s, %s, %s, %s, 0, 0, 0, 0, 0, 'out_of_stock', false)",
                (shop.store_a, s, shirt, TODAY - timedelta(days=n)),
            )
    await run(shop)
    assert shirt not in promoted(test_db, shop.store_a)
    assert shop.mug in promoted(test_db, shop.store_a)  # the steady mug still is
