"""The job that learns each store's own seasons (S-5.2, type 5), on a real database
(aiaxon_test, the API's role, so Row-Level Security is on), and its place in the worker.

Umbrella history, hand numbers: every day from 2026-01-01 to 2027-03-04, 3 a day in
Nov–Feb and 1 a day otherwise; now = 2027-03-05 (Jerusalem). Full months of the last 24:
Jan 2026 .. Feb 2027 = 14 months. Calendar-month means: Jan 93, Feb 84, Nov 90, Dec 93,
Mar/May/Jul/Aug/Oct 31, Apr/Jun/Sep 30 -> overall (360 + 155 + 90) / 12 = 50.42.
Indexes: Jan 1.84, Feb 1.67, Nov 1.79, Dec 1.84, the rest about 0.6 -> season Nov–Feb,
uplift (93 + 84 + 90 + 93) / 4 / 50.42 = 90 / 50.42 = 1.785 -> 1.79.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege

from app.jobs import LEARN_SEASONS
from app.reorder.decisions_job import refresh_reorder_decisions
from app.seasons.learn_job import learn_store_seasons
from app.worker import (
    JOBS,
    WorkerSettings,
    learn_seasons_all_stores,
    learn_seasons_store,
)
from tests.test_forecast_job import FakeRedis
from tests.test_reorder_decisions_job import Shop, shop  # noqa: F401  (a fixture used by name)
from tests.test_store_isolation import app_connection, ids

NOW = datetime(2027, 3, 5, 10, 0, tzinfo=UTC)  # 12:00 in Jerusalem
FIRST, LAST = date(2026, 1, 1), date(2027, 3, 4)


def winter_units(first=FIRST, last=LAST):
    return [3 if (first + timedelta(days=n)).month in (11, 12, 1, 2) else 1 for n in
            range((last - first).days + 1)]  # fmt: skip


def umbrella(test_db, store_id, season="winter", units=None, last=LAST, stock=10):
    with psycopg.connect(test_db.admin) as conn:
        s = Shop(conn, store_id)
        product = s.product("Umbrella", season=season)
        variant = s.variant(product, stock=stock)
        s.sales(product, variant, last, units if units is not None else winter_units())
    return product, variant


def rows(test_db, store_id=None):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT store_id, product_id, season_start_month, season_end_month, uplift,"
            " months_of_history, made_on FROM mart.store_seasons"
            + (" WHERE store_id = %s" if store_id else ""),
            (store_id,) if store_id else (),
        ).fetchall()


@pytest.mark.anyio
async def test_the_umbrellas_learn_nov_to_feb_uplift_1_79(test_db, shop):  # noqa: F811
    product, _ = umbrella(test_db, shop.store_a)
    assert await learn_store_seasons(shop.store_a, shop.engine, NOW) == {"learned": 1}
    assert rows(test_db) == [
        (shop.store_a, product, 11, 2, Decimal("1.79"), 14, date(2027, 3, 5)),
    ]


@pytest.mark.anyio
async def test_less_than_12_months_or_flat_sales_learn_nothing(test_db, shop):  # noqa: F811
    # 2026-04-01 .. 2027-03-04: 11 full months (Apr .. Feb) -> nothing
    short = date(2026, 4, 1)
    umbrella(test_db, shop.store_a, units=winter_units(first=short))
    # flat 2 a day for 14 months -> no season
    umbrella(test_db, shop.store_a, units=[2] * len(winter_units()))
    assert await learn_store_seasons(shop.store_a, shop.engine, NOW) == {"learned": 0}
    assert rows(test_db) == []


@pytest.mark.anyio
async def test_out_of_stock_days_do_not_count(test_db, shop):  # noqa: F811
    """All of July 2026 out of stock (0 sold, not usable): the month is missing, not an
    "off season" 0, and 13 months are left -> the same season, 13 months of history."""
    product, variant = umbrella(test_db, shop.store_a)
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE mart.daily_sales SET units_sold = 0, stock_status = 'out_of_stock'"
            " WHERE variant_id = %s AND day >= '2026-07-01' AND day < '2026-08-01'",
            (variant,),
        )
    await learn_store_seasons(shop.store_a, shop.engine, NOW)
    ((_, _, start, end, _, months, _),) = rows(test_db)
    assert (start, end, months) == (11, 2, 13)


@pytest.mark.anyio
async def test_a_run_replaces_only_this_stores_rows(test_db, shop):  # noqa: F811
    product_a, variant_a = umbrella(test_db, shop.store_a)
    product_b, _ = umbrella(test_db, shop.store_b)
    await learn_store_seasons(shop.store_a, shop.engine, NOW)
    await learn_store_seasons(shop.store_b, shop.engine, NOW)
    assert len(rows(test_db)) == 2
    # Store A's umbrella now sells flat: the next run removes its row, store B keeps its own.
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE mart.daily_sales SET units_sold = 2 WHERE variant_id = %s", (variant_a,)
        )
    assert await learn_store_seasons(shop.store_a, shop.engine, NOW) == {"learned": 0}
    assert [r[1] for r in rows(test_db)] == [product_b]


@pytest.mark.anyio
async def test_outside_the_learned_months_the_reorder_job_keeps_the_calendar(
    test_db,
    shop,  # noqa: F811
):
    """Umbrellas confirmed winter, own season Nov–Feb, 2027-03-05, stock 10, rate = the
    28-day average of the 1-a-day March days and 3-a-day February days.
    This test used to expect NO decision once the season was learned (the learned
    months replaced the calendar). The controller's final ruling (I-1/I-2): a learned
    season may only make an order smaller and never blocks by itself; March is outside
    the learned Nov–Feb, so the calendar's winter (to 03-31) applies: the same decision,
    same id and numbers, before and after learning."""
    from app.forecast.job import rebuild_forecasts
    from app.llm.fake import DraftLLM

    umbrella(test_db, shop.store_a)
    await rebuild_forecasts(shop.store_a, shop.engine)
    llm = DraftLLM()

    def pending():
        with psycopg.connect(test_db.admin) as conn:
            return conn.execute(
                "SELECT id, numbers FROM core.decisions"
                " WHERE status = 'pending' AND type = 'reorder'"
            ).fetchall()

    counts = await refresh_reorder_decisions(shop.store_a, shop.engine, llm, NOW)
    assert counts["created"] == 1  # the calendar: winter until 03-31
    before = pending()
    assert (await learn_store_seasons(shop.store_a, shop.engine, NOW))["learned"] == 1
    await refresh_reorder_decisions(shop.store_a, shop.engine, llm, NOW)
    assert pending() == before


def test_store_a_cannot_read_or_write_store_b_seasons(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        products = {}
        for store, name in ((two_stores.store_a, "a"), (two_stores.store_b, "b")):
            products[store] = conn.execute(
                "INSERT INTO core.products (store_id, platform_id, title, status)"
                " VALUES (%s, %s, 'Umbrella', 'ACTIVE') RETURNING id",
                (store, f"product-{name}"),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO mart.store_seasons (store_id, product_id, season_start_month,"
                " season_end_month, uplift, months_of_history, made_on)"
                " VALUES (%s, %s, 11, 2, 1.80, 12, '2027-03-05')",
                (store, products[store]),
            )
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT store_id FROM mart.store_seasons") == {two_stores.store_a}
        conn.execute("DELETE FROM mart.store_seasons")  # deletes only A's row
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO mart.store_seasons (store_id, product_id, season_start_month,"
                " season_end_month, uplift, months_of_history, made_on)"
                " VALUES (%s, %s, 11, 2, 1.80, 12, '2027-03-05')",
                (two_stores.store_b, products[two_stores.store_b]),
            )
        conn.rollback()
    assert len(rows(test_db, two_stores.store_b)) == 1


# ---- in the worker ------------------------------------------------------------------


def test_the_job_is_registered_and_runs_nightly_at_3_10_utc():
    assert learn_seasons_store.__name__ == LEARN_SEASONS and learn_seasons_store in JOBS
    (nightly,) = [c for c in WorkerSettings.cron_jobs if c.coroutine is learn_seasons_all_stores]
    assert (nightly.hour, nightly.minute) == (3, 10)


@pytest.mark.anyio
async def test_the_nightly_job_queues_one_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await learn_seasons_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(LEARN_SEASONS, store, f"{LEARN_SEASONS}:{store}")]


@pytest.mark.anyio
async def test_the_worker_job_runs_the_learning(monkeypatch):
    store = "11111111-1111-1111-1111-111111111111"
    seen = []

    async def fake_learn(store_id, engine, now):
        seen.append(str(store_id))
        return {"learned": 3}

    monkeypatch.setattr("app.worker.learn_store_seasons", fake_learn)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    assert await learn_seasons_store({}, store) == {"learned": 3}
    assert seen == [store]
