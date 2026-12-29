"""The reorder decisions job (S-3.4) on a real database (aiaxon_test, the API's role,
so Row-Level Security is on). Rows are inserted as the owner; the forecast is the real
job (app/forecast/job.py), so the rate is the 28-day average of the daily sales.

Both stores are in Asia/Jerusalem. Defaults: lead time 7, cover target 14.
Every number was calculated by hand in the test's comment.
"""

import logging
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url
from app.forecast.job import rebuild_forecasts
from app.jobs import (
    DEAD_STOCK_DECISIONS,
    FORECAST,
    LEARN_SEASONS,
    PROFIT_DECISIONS,
    PROMOTE_DECISIONS,
    REORDER_DECISIONS,
    queue_forecast,
)
from app.llm.fake import DraftLLM, FakeLLM
from app.reorder.decisions_job import refresh_reorder_decisions
from app.worker import (
    WorkerSettings,
    forecast_store,
    reorder_decisions_all_stores,
    reorder_decisions_store,
    sync_store_history,
)
from tests.test_forecast_job import FakeRedis

# 12:00 in Jerusalem on 2027-03-25 (UTC+2 until DST starts on 03-26).
UMBRELLA_NOW = datetime(2027, 3, 25, 10, 0, tzinfo=UTC)


class Shop:
    """Inserts one store's catalogue and daily sales as the owner."""

    def __init__(self, conn, store_id):
        self.conn, self.store_id = conn, store_id

    def product(self, title, season=None, lead_time=None, status="ACTIVE"):
        product = self.conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, %s, %s, %s) RETURNING id",
            (self.store_id, f"p-{uuid4()}", title, status),
        ).fetchone()[0]
        if season:
            self.season(product, season)
        if lead_time:
            self.conn.execute(
                "INSERT INTO core.product_lead_times (store_id, product_id, lead_time_days)"
                " VALUES (%s, %s, %s)",
                (self.store_id, product, lead_time),
            )
        return product

    def season(self, product, season, status="confirmed"):
        self.conn.execute(
            "INSERT INTO core.product_seasons (store_id, product_id, season, source, status)"
            " VALUES (%s, %s, %s, 'owner', %s)"
            " ON CONFLICT (store_id, product_id) DO UPDATE SET season = EXCLUDED.season,"
            " status = EXCLUDED.status, source = EXCLUDED.source",
            (self.store_id, product, season, status),
        )

    def variant(self, product, stock=0, title="Default Title", tracked=True):
        variant = self.conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, %s, %s, 50, %s) RETURNING id",
            (self.store_id, product, f"v-{uuid4()}", title, tracked),
        ).fetchone()[0]
        if stock is not None:
            self.conn.execute(
                "INSERT INTO core.stock_levels"
                " (store_id, variant_id, location_platform_id, location_name, available)"
                " VALUES (%s, %s, 'loc', 'Shop', %s)",
                (self.store_id, variant, stock),
            )
        return variant

    def sales(self, product, variant, last_day, units, status="in_stock"):
        """One daily_sales row per value of `units`, the last one on `last_day`."""
        first = last_day - timedelta(days=len(units) - 1)
        for n, sold in enumerate(units):
            self.conn.execute(
                "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day,"
                " units_sold, orders, net_sales, units_returned, returns_value,"
                " stock_status, store_closed)"
                " VALUES (%s, %s, %s, %s, %s, %s, 0, 0, 0, %s, false)",
                (self.store_id, variant, product, first + timedelta(days=n), sold, sold, status),
            )


@pytest.fixture
async def shop(test_db, two_stores):
    two_stores.engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield two_stores
    await two_stores.engine.dispose()


def add(
    test_db,
    store_id,
    title,
    season,
    days=28,
    pattern=(5, 6),
    last_day=date(2027, 3, 24),
    stock=0,
    lead_time=None,
):
    """A product with one variant and `days` days of sales alternating `pattern`."""
    with psycopg.connect(test_db.admin) as conn:
        s = Shop(conn, store_id)
        product = s.product(title, season=season, lead_time=lead_time)
        variant = s.variant(product, stock=stock)
        s.sales(product, variant, last_day, [pattern[n % len(pattern)] for n in range(days)])
    return product, variant


async def run(shop, store=None, now=UMBRELLA_NOW, llm=None, forecast=True):
    store = store or shop.store_a
    if forecast:
        await rebuild_forecasts(store, shop.engine)
    return await refresh_reorder_decisions(store, shop.engine, llm or DraftLLM(), now)


def reorders(test_db, store_id):
    """{(variant_id, reason, status): row} of one store's reorder decisions."""
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute(
            "SELECT id, product_id, variant_id, reason, status, numbers, confidence,"
            " explanation, created_at FROM core.decisions"
            " WHERE store_id = %s AND type = 'reorder'",
            (store_id,),
        ).fetchall()
    return {(r[2], r[3], r[4]): r for r in rows}


def values(row):
    return {n["name"]: n["value"] for n in row[5]}


# ---- anti-goals through the job (intent §10) ---------------------------------------


@pytest.mark.anyio
async def test_umbrellas_tagged_winter_at_the_end_of_winter_get_no_order(shop, test_db):
    """Today 2027-03-25, 28 days of 5-6 a day, stock 0, lead 7: the delivery would arrive
    04-01, after winter ends (03-31) -> no reorder decision at all."""
    add(test_db, shop.store_a, "Umbrella", "winter")
    counts = await run(shop)
    assert counts["created"] == 0
    assert reorders(test_db, shop.store_a) == {}


@pytest.mark.anyio
async def test_the_same_umbrellas_tagged_all_year_get_an_order(shop, test_db):
    # rate (5 + 6) / 2 = 5.5, stock 0 -> ceil(5.5 × 21) = ceil(115.5) = 116, not capped
    product, variant = add(test_db, shop.store_a, "Umbrella", "all_year")
    counts = await run(shop)
    assert counts["created"] == 1
    ((key, row),) = reorders(test_db, shop.store_a).items()
    assert key == (variant, "reorder", "pending") and row[1] == product
    assert row[5] == [
        {"name": "units_in_stock", "value": "0", "unit": "units"},
        {"name": "daily_forecast", "value": "5.50", "unit": "units"},
        {"name": "days_of_cover", "value": "0.0", "unit": "days"},
        {"name": "supplier_lead_time", "value": "7", "unit": "days"},
        {"name": "cover_target", "value": "14", "unit": "days"},
        {"name": "order_quantity", "value": "116", "unit": "units"},
    ]
    assert row[6] == "medium"  # 28 usable days
    assert "116" in row[7] and "עונה" not in row[7]  # explained, no season claimed


@pytest.mark.anyio
async def test_summer_shirts_at_the_end_of_summer_are_capped(shop, test_db):
    # 2027-09-20: summer ends 09-30, arrival 09-27 -> 4 days × 9.5 = 38 <= 39 (not 200)
    now = datetime(2027, 9, 20, 9, 0, tzinfo=UTC)
    add(
        test_db, shop.store_a, "Summer shirt", "summer", pattern=(9, 10), last_day=date(2027, 9, 19)
    )
    await run(shop, now=now)
    ((key, row),) = reorders(test_db, shop.store_a).items()
    assert key[1] == "reorder_capped"
    assert int(values(row)["order_quantity"]) <= 39
    assert values(row)["order_quantity"] == "38"
    assert values(row)["days_to_season_end"] == "10"
    assert "העונה" in row[7] and "10" in row[7]


@pytest.mark.anyio
async def test_a_product_without_a_season_gets_one_before_the_guard(shop, test_db):
    """No season row: the job asks the (draft) LLM first, which says winter for an
    umbrella, so the guard stops the order (the first sync's race, new products)."""
    add(test_db, shop.store_a, "Umbrella", None)
    counts = await run(shop)
    assert counts["seasons_suggested"] == 1 and counts["created"] == 0
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT season, status FROM core.product_seasons").fetchall() == [
            ("winter", "suggested")
        ]


@pytest.mark.anyio
async def test_umbrellas_without_any_tag_are_low_short_and_season_unknown(shop, test_db):
    """Late March, the LLM gives no season code -> no tag. The guard cannot check the
    season: LOW confidence, season_unknown (the card says so), and only a short cover
    (phase-3 review C-1): ceil(5.5 × (7 + 7)) = 77, never a sure "order 116"."""
    add(test_db, shop.store_a, "Umbrella", None)
    counts = await run(shop, llm=FakeLLM("no digits here"))
    assert counts["seasons_suggested"] == 0
    ((key, row),) = reorders(test_db, shop.store_a).items()
    assert key[1] == "reorder_capped" and "days_to_season_end" not in values(row)
    assert (values(row)["order_quantity"], values(row)["short_cover_days"]) == ("77", "14")
    assert row[6] == "low"
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT season_unknown FROM core.decisions").fetchone() == (True,)
    # The owner confirms all_year: the same decision is refreshed (same id): known,
    # medium (28 usable days), the full ceil(5.5 × 21) = 116.
    with psycopg.connect(test_db.admin) as conn:
        Shop(conn, shop.store_a).season(row[1], "all_year")
    await run(shop)
    ((key2, again),) = reorders(test_db, shop.store_a).items()
    assert (again[0], again[6], key2[1]) == (row[0], "medium", "reorder")
    assert values(again)["order_quantity"] == "116"
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT season_unknown FROM core.decisions").fetchone() == (False,)


@pytest.mark.anyio
@pytest.mark.parametrize("suggested", [None, "all_year"])
async def test_rain_boots_with_no_confirmed_season_get_a_short_low_order(shop, test_db, suggested):
    """Phase-3 review C-1 through the job: "Rain boots" on 2027-03-20, 28 days of 5-6 a
    day, stock 0, lead 7. The draft LLM finds no keyword -> "unknown" -> no tag; or the
    LLM suggested all_year (not confirmed). Either way: ceil(5.5 × 14) = 77, not 116,
    low, season_unknown."""
    now = datetime(2027, 3, 20, 10, 0, tzinfo=UTC)
    product, _ = add(test_db, shop.store_a, "Rain boots", None, last_day=date(2027, 3, 19))
    if suggested:
        with psycopg.connect(test_db.admin) as conn:
            conn.execute(
                "INSERT INTO core.product_seasons (store_id, product_id, season, source,"
                " status, suggested_season) VALUES (%s, %s, %s, 'llm', 'suggested', %s)",
                (shop.store_a, product, suggested, suggested),
            )
    counts = await run(shop, now=now)
    assert counts["seasons_suggested"] == 0
    ((key, row),) = reorders(test_db, shop.store_a).items()
    assert (key[1], values(row)["order_quantity"], row[6]) == ("reorder_capped", "77", "low")
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT season_unknown FROM core.decisions").fetchone() == (True,)
        # The draft LLM's "unknown" is remembered (0018), not saved as all_year.
        tag = conn.execute("SELECT season, status FROM core.product_seasons").fetchone()
    assert tag == ((None, "suggested") if suggested is None else ("all_year", "suggested"))


# ---- a reason flip is the same question (fix round 1) -----------------------------


@pytest.mark.anyio
async def test_a_reorder_that_turns_capped_keeps_its_card(shop, test_db):
    # 03-20, rate 5.5, stock 0. all_year: ceil(5.5 × 21) = 116. Tagged winter: arrival
    # 03-27, 5 days to 03-31 -> ceil(27.5) = 28, capped. Same id, new reason and numbers.
    now = datetime(2027, 3, 20, 10, 0, tzinfo=UTC)
    product, variant = add(
        test_db, shop.store_a, "Umbrella", "all_year", last_day=date(2027, 3, 19)
    )
    await run(shop, now=now)
    (first,) = reorders(test_db, shop.store_a).values()
    with psycopg.connect(test_db.admin) as conn:
        Shop(conn, shop.store_a).season(product, "winter")
    counts = await run(shop, now=now)
    assert (counts["created"], counts["updated"], counts["removed"]) == (0, 1, 0)
    ((key, row),) = reorders(test_db, shop.store_a).items()
    assert key == (variant, "reorder_capped", "pending")
    assert (row[0], row[8]) == (first[0], first[8])  # same id, same created_at
    assert values(row)["order_quantity"] == "28"


@pytest.mark.anyio
async def test_a_rejected_reorder_is_not_asked_again_when_it_turns_capped(shop, test_db):
    now = datetime(2027, 3, 20, 10, 0, tzinfo=UTC)
    product, variant = add(test_db, shop.store_a, "Umbrella", "winter", last_day=date(2027, 3, 19))
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, variant_id, reason,"
            " confidence, status, decided_at) VALUES (%s, 'reorder', %s, %s, 'reorder',"
            " 'high', 'rejected', %s)",
            (shop.store_a, product, variant, now - timedelta(days=10)),
        )
    counts = await run(shop, now=now)  # today the plan is 'reorder_capped'
    assert (counts["created"], counts["skipped_recent"]) == (0, 1)


# ---- the store's local date -------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "now, order",
    [
        # 23:30 on 03-24 in Jerusalem: arrival 03-31, the last day of winter -> 1 day × 5.5 -> 6
        (datetime(2027, 3, 24, 21, 30, tzinfo=UTC), "6"),
        # 00:30 on 03-25 in Jerusalem (still 03-24 in UTC): arrival 04-01 -> nothing
        (datetime(2027, 3, 24, 22, 30, tzinfo=UTC), None),
    ],
)
async def test_today_is_the_stores_local_date(shop, test_db, now, order):
    add(test_db, shop.store_a, "Umbrella", "winter")
    await run(shop, now=now)
    found = [values(row)["order_quantity"] for row in reorders(test_db, shop.store_a).values()]
    assert found == ([] if order is None else [order])


# ---- per variant, lead time, unknown rate -----------------------------------------


@pytest.mark.anyio
async def test_each_variant_gets_its_own_decision(shop, test_db):
    last = date(2027, 3, 24)
    with psycopg.connect(test_db.admin) as conn:
        s = Shop(conn, shop.store_a)
        product = s.product("Shirt", season="all_year", lead_time=3)
        small = s.variant(product, stock=2, title="S")
        large = s.variant(product, stock=500, title="L")
        s.sales(product, small, last, [4] * 28)
        s.sales(product, large, last, [4] * 28)
    await run(shop)
    # S: stock 2, rate 4, L 3 -> cover 0.5 < 10 -> ceil(4 × 17 − 2) = 66. L: enough stock.
    ((key, row),) = reorders(test_db, shop.store_a).items()
    assert key == (small, "reorder", "pending") and row[1] == product
    assert (values(row)["supplier_lead_time"], values(row)["order_quantity"]) == ("3", "66")


@pytest.mark.anyio
async def test_a_variant_out_of_stock_all_month_has_no_rate_and_no_decision(shop, test_db):
    """Review focus 2: no usable day -> the 28-day average is 0 = unknown, not infinite."""
    with psycopg.connect(test_db.admin) as conn:
        s = Shop(conn, shop.store_a)
        product = s.product("Charger", season="all_year")
        variant = s.variant(product, stock=0)
        s.sales(product, variant, date(2027, 3, 24), [0] * 28, status="out_of_stock")
    counts = await run(shop)
    assert counts["created"] == 0


@pytest.mark.anyio
async def test_untracked_archived_or_unknown_stock_is_left_out(shop, test_db):
    last = date(2027, 3, 24)
    with psycopg.connect(test_db.admin) as conn:
        s = Shop(conn, shop.store_a)
        p1 = s.product("Untracked", season="all_year")
        v1 = s.variant(p1, stock=0, tracked=False)
        p2 = s.product("Archived", season="all_year", status="ARCHIVED")
        v2 = s.variant(p2, stock=0)
        p3 = s.product("No stock row", season="all_year")
        v3 = s.variant(p3, stock=None)
        for p, v in ((p1, v1), (p2, v2), (p3, v3)):
            s.sales(p, v, last, [5] * 28)
    counts = await run(shop)
    assert counts["created"] == 0


# ---- running again ----------------------------------------------------------------


@pytest.mark.anyio
async def test_refresh_then_the_owner_corrects_the_season_and_the_decision_goes(shop, test_db):
    product, variant = add(test_db, shop.store_a, "Umbrella", "all_year")
    await run(shop)
    first = reorders(test_db, shop.store_a)[(variant, "reorder", "pending")]
    counts = await run(shop)
    assert (counts["created"], counts["updated"], counts["removed"]) == (0, 1, 0)
    again = reorders(test_db, shop.store_a)[(variant, "reorder", "pending")]
    assert (again[0], again[8]) == (first[0], first[8])  # same id, same created_at

    with psycopg.connect(test_db.admin) as conn:
        Shop(conn, shop.store_a).season(product, "winter")
    counts = await run(shop)
    assert (counts["created"], counts["removed"]) == (0, 1)
    assert reorders(test_db, shop.store_a) == {}


@pytest.mark.anyio
async def test_a_decision_the_owner_rejected_is_not_asked_again_for_30_days(shop, test_db):
    product, variant = add(test_db, shop.store_a, "Umbrella", "all_year")
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, variant_id, reason,"
            " confidence, status, decided_at) VALUES (%s, 'reorder', %s, %s, 'reorder',"
            " 'high', 'rejected', %s)",
            (shop.store_a, product, variant, UMBRELLA_NOW - timedelta(days=29)),
        )
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (0, 1)


@pytest.mark.anyio
async def test_a_demo_decision_without_a_reason_is_never_removed(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        demo = conn.execute(
            "INSERT INTO core.decisions (store_id, type, confidence)"
            " VALUES (%s, 'reorder', 'low') RETURNING id",
            (shop.store_a,),
        ).fetchone()[0]
    await run(shop)
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT id FROM core.decisions").fetchall() == [(demo,)]


# ---- one store never touches another ---------------------------------------------


@pytest.mark.anyio
async def test_store_a_never_reads_or_changes_store_b(shop, test_db):
    add(test_db, shop.store_b, "B umbrella", "all_year")
    b_product, b_variant = add(test_db, shop.store_b, "B shirt", "all_year")
    with psycopg.connect(test_db.admin) as conn:
        b_pending = conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, variant_id, reason,"
            " confidence) VALUES (%s, 'reorder', %s, %s, 'reorder', 'high') RETURNING id",
            (shop.store_b, b_product, b_variant),
        ).fetchone()[0]
    await rebuild_forecasts(shop.store_b, shop.engine)
    counts = await run(shop)
    assert counts["created"] == 0 and counts["removed"] == 0
    assert reorders(test_db, shop.store_a) == {}
    assert [row[0] for row in reorders(test_db, shop.store_b).values()] == [b_pending]


# ---- the worker ----------------------------------------------------------------


def test_the_job_is_registered_and_runs_at_2_50_utc():
    assert reorder_decisions_store.__name__ == REORDER_DECISIONS
    assert reorder_decisions_store in WorkerSettings.functions
    (nightly,) = [
        c for c in WorkerSettings.cron_jobs if c.coroutine is reorder_decisions_all_stores
    ]
    assert (nightly.hour, nightly.minute) == (2, 50)


@pytest.mark.anyio
async def test_the_nightly_job_queues_one_job_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await reorder_decisions_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(REORDER_DECISIONS, store, f"{REORDER_DECISIONS}:{store}")]


@pytest.mark.anyio
async def test_the_worker_job_runs_the_refresh_with_the_draft_llm(monkeypatch):
    calls = []

    async def fake_refresh(store_id, engine, llm, now):
        calls.append((str(store_id), type(llm), now.tzinfo))
        return {"created": 0}

    async def no_alerts(*args):  # tests/test_alerts.py tests them
        return {}

    monkeypatch.setattr("app.worker.refresh_reorder_decisions", fake_refresh)
    monkeypatch.setattr("app.worker.send_urgent_alerts", no_alerts)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    store = "11111111-1111-1111-1111-111111111111"
    assert await reorder_decisions_store({}, store) == {"created": 0, "alerts": {}}
    assert calls == [(store, DraftLLM, UTC)]


@pytest.mark.anyio
async def test_the_first_sync_queues_forecast_profit_and_seasons_only(monkeypatch):
    store = "11111111-1111-1111-1111-111111111111"

    async def fake_platform_of(store_id):
        return object()

    async def fake_sync_history(*args, **kwargs):
        return {}

    async def fake_daily_sales(store_id, engine):
        return 0

    monkeypatch.setattr("app.worker.platform_of", fake_platform_of)
    monkeypatch.setattr("app.worker.get_cipher", lambda settings: None)
    monkeypatch.setattr("app.worker.webhook_url", lambda platform: None)
    monkeypatch.setattr("app.worker.sync_history", fake_sync_history)
    monkeypatch.setattr("app.worker.rebuild_daily_sales", fake_daily_sales)
    redis = FakeRedis()

    await sync_store_history({"redis": redis}, store)

    # The reorder and dead-stock decisions are NOT queued here (they would race the
    # forecast): the forecast job queues them when it is done (next test).
    # No season job either (phase-3 review I-2): the reorder job suggests them itself.
    assert [job[0] for job in redis.jobs] == [FORECAST, PROFIT_DECISIONS]
    assert all(job[2] == f"{job[0]}:{store}" for job in redis.jobs)


class KwargsRedis(FakeRedis):
    def __init__(self):
        super().__init__()
        self.kwargs = []

    async def enqueue_job(self, function, *args, **kwargs):
        self.kwargs.append({k: v for k, v in kwargs.items() if k != "_job_id"})
        await super().enqueue_job(function, *args, **kwargs)


@pytest.mark.anyio
async def test_the_first_sync_asks_the_forecast_to_queue_the_decisions(monkeypatch):
    store = "11111111-1111-1111-1111-111111111111"
    redis = KwargsRedis()
    await queue_forecast(redis, UUID(store), then_decisions=True)
    assert redis.kwargs == [{"then_decisions": True}]


@pytest.mark.anyio
@pytest.mark.parametrize("then_decisions", [True, False])
async def test_the_forecast_job_queues_reorder_dead_stock_and_promote_when_done(
    monkeypatch, then_decisions
):
    store = "11111111-1111-1111-1111-111111111111"
    steps = []

    async def fake_rebuild(store_id, engine):
        steps.append("forecast")
        return 5

    monkeypatch.setattr("app.worker.rebuild_forecasts", fake_rebuild)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    redis = FakeRedis()
    assert await forecast_store({"redis": redis}, store, then_decisions) == {"forecast_rows": 5}
    expected = (
        [
            (REORDER_DECISIONS, store, f"{REORDER_DECISIONS}:{store}"),
            (DEAD_STOCK_DECISIONS, store, f"{DEAD_STOCK_DECISIONS}:{store}"),
            (PROMOTE_DECISIONS, store, f"{PROMOTE_DECISIONS}:{store}"),
            (LEARN_SEASONS, store, f"{LEARN_SEASONS}:{store}"),
        ]
        if then_decisions
        else []  # the nightly forecast: the decisions have their own crons
    )
    assert steps == ["forecast"] and redis.jobs == expected


@pytest.mark.anyio
async def test_a_promise_in_a_reorder_explanation_is_not_shown(shop, test_db, caplog):
    """Final review I-3: type 1 through app/decisions/refresh.py. The decision is saved
    with its numbers, without the text; the log has the matched word only."""
    add(test_db, shop.store_a, "Umbrella", "all_year")
    caplog.set_level(logging.WARNING)
    counts = await run(shop, llm=FakeLLM("Order now and you will earn more."))
    assert counts["created"] == 1 and counts["no_explanation"] == 1
    ((_, row),) = reorders(test_db, shop.store_a).items()
    assert row[7] is None and values(row)["order_quantity"]
    assert "promise words" in caplog.text and "Order now" not in caplog.text
