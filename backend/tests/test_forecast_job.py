"""The forecast job (S-2.4): which method each product gets, and the rows in mart.forecasts.

The pure tests use small synthetic stores (few products, a clear weekday pattern,
closed on Saturdays) so they stay fast. The DB tests use the fake Shopify store.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import psycopg
import pytest

from app.forecast import job
from app.forecast.job import MIN_PRODUCT_DAYS, MIN_STORE_DAYS, forecast_store, rebuild_forecasts
from app.forecast.simple import HORIZON_DAYS, History, average_28
from app.jobs import FORECAST
from app.sales.daily_job import rebuild_daily_sales
from app.worker import WorkerSettings, forecast_all_stores, sync_store_history
from app.worker import forecast_store as forecast_store_job

ORIGIN = date(2024, 1, 1)  # a Monday
SATURDAYS = [5, 12, 19, 26]  # forecast days that fall on a Saturday (ORIGIN is a Monday)
WEEKDAY_UNITS = [6, 6, 6, 6, 2, 0, 3]  # Mon-Thu 6, Fri 2, Sat closed, Sun 3


def shop(days, products=3, units_per_day=WEEKDAY_UNITS):
    """Histories ending the day before ORIGIN; the store is closed on Saturdays."""
    first = ORIGIN - timedelta(days=days)
    dates = [first + timedelta(days=n) for n in range(days)]
    units = [units_per_day[d.weekday()] for d in dates]
    usable = [d.weekday() != 5 for d in dates]
    closed = [d for d in dates if d.weekday() == 5]
    return {f"p{n}": History(units, usable) for n in range(products)}, closed


def young_product(days):
    """A product added `days` days ago, also closed on Saturdays."""
    long, _ = shop(days, products=1)
    return long["p0"]


def check_shape(forecasts):
    for forecast in forecasts.values():
        assert len(forecast.units) == HORIZON_DAYS
        assert all(value >= 0 for value in forecast.units)


# ---- which method: the rules in order ---------------------------------------


def test_a_store_with_less_than_65_weeks_gets_the_average(monkeypatch):
    # Rule 1 comes first: even with the model switched on, a young store is not trained.
    monkeypatch.setattr(job, "USE_MODEL", True)
    histories, closed = shop(MIN_STORE_DAYS - 1)
    forecasts = forecast_store(histories, ORIGIN, closed)
    assert set(forecasts) == set(histories)
    assert {(f.method, f.reason) for f in forecasts.values()} == {
        ("average_28", "little_store_history")
    }
    check_shape(forecasts)


def test_with_the_model_switched_off_a_long_store_gets_the_average():
    # The real setting: in S-2.3 the model did not beat the 28-day average.
    assert job.USE_MODEL is False
    histories, closed = shop(MIN_STORE_DAYS)
    forecasts = forecast_store(histories, ORIGIN, closed)
    assert {(f.method, f.reason) for f in forecasts.values()} == {
        ("average_28", "model_not_better")
    }
    check_shape(forecasts)


def test_a_store_the_model_cannot_learn_from_gets_the_average(monkeypatch):
    # Long enough, but nothing ever sold: train() raises, so we fall back.
    monkeypatch.setattr(job, "USE_MODEL", True)
    histories, closed = shop(MIN_STORE_DAYS, units_per_day=[0] * 7)
    forecasts = forecast_store(histories, ORIGIN, closed)
    assert {(f.method, f.reason) for f in forecasts.values()} == {
        ("average_28", "little_store_history")
    }
    assert all(f.units == [0.0] * HORIZON_DAYS for f in forecasts.values())


@pytest.fixture(scope="module")
def with_model():
    """A long store (model switched on), one product added 6 days ago and one 7 days ago."""
    histories, closed = shop(MIN_STORE_DAYS + 25)
    histories["young"] = young_product(MIN_PRODUCT_DAYS - 1)
    histories["week_old"] = young_product(MIN_PRODUCT_DAYS)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(job, "USE_MODEL", True)
        return histories, forecast_store(histories, ORIGIN, closed)


def test_older_products_get_the_model_and_a_young_one_the_average(with_model):
    _, forecasts = with_model
    assert {key: (f.method, f.reason) for key, f in forecasts.items()} == {
        "p0": ("model", None),
        "p1": ("model", None),
        "p2": ("model", None),
        "young": ("average_28", "little_product_history"),
        "week_old": ("model", None),  # a full week is enough
    }
    check_shape(forecasts)


def test_the_model_forecast_follows_the_weekday_pattern(with_model):
    _, forecasts = with_model
    units = forecasts["p0"].units
    assert units[0] > units[4]  # Monday (6 sold) above Friday (2 sold)
    assert all(type(value) is float for value in units)


# ---- closed weekdays ---------------------------------------------------------


def test_closed_weekdays_are_zero_with_the_model_and_with_the_average(with_model):
    _, forecasts = with_model
    for key in ("p0", "young"):  # one model forecast, one average
        units = forecasts[key].units
        assert [units[n] for n in SATURDAYS] == [0.0] * 4
        assert units[0] > 0  # a Monday is open


def test_the_average_is_the_28_day_average_on_open_days():
    histories, closed = shop(MIN_STORE_DAYS)
    forecasts = forecast_store(histories, ORIGIN, closed)
    # Last 28 days = 4 weeks; Saturdays are not usable: (4 x 29) / (4 x 6) = 116 / 24.
    rate = average_28(histories["p0"])[0]
    assert rate == pytest.approx(116 / 24)
    expected = [0.0 if n in SATURDAYS else rate for n in range(HORIZON_DAYS)]
    assert forecasts["p0"].units == pytest.approx(expected)


def test_an_empty_store_has_no_forecasts():
    assert forecast_store({}, ORIGIN, []) == {}


# ---- built from mart.daily_sales (fake Shopify, real test database) -----------

TOMORROW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def query(test_db, sql, *params):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(sql, params).fetchall()


async def synced(fake_store):
    """The fake store after its history sync and daily sales: 2 variants x 366 days."""
    await fake_store.run()
    await rebuild_daily_sales(fake_store.store_id, fake_store.engine, now=TOMORROW)


@pytest.mark.anyio
async def test_forecasts_are_written_for_every_variant_with_daily_sales(fake_store, test_db):
    await synced(fake_store)
    written = await rebuild_forecasts(fake_store.store_id, fake_store.engine)

    assert written == 2 * HORIZON_DAYS
    # Daily sales end 13 Dec 2026, so the forecast starts 14 Dec, for 28 days.
    assert query(
        test_db,
        "SELECT DISTINCT made_on::text, min(day)::text, max(day)::text, count(*)"
        " FROM mart.forecasts GROUP BY made_on, variant_id",
    ) == [("2026-12-14", "2026-12-14", "2027-01-10", HORIZON_DAYS)]
    # 366 days of history is less than 65 weeks (455 days).
    assert query(test_db, "SELECT DISTINCT method, reason FROM mart.forecasts") == [
        ("average_28", "little_store_history")
    ]
    # No sale in the last 28 days (the last one was on 1 Mar 2026) -> 0 a day.
    assert query(test_db, "SELECT DISTINCT units::text FROM mart.forecasts") == [("0.0000",)]
    # product_id is the variant's product.
    assert query(
        test_db,
        "SELECT count(*) FROM mart.forecasts f JOIN core.variants v"
        " ON v.id = f.variant_id AND v.product_id = f.product_id",
    ) == [(2 * HORIZON_DAYS,)]


@pytest.mark.anyio
async def test_rebuilding_forecasts_replaces_not_adds(fake_store, test_db):
    await synced(fake_store)
    await rebuild_forecasts(fake_store.store_id, fake_store.engine)
    await rebuild_forecasts(fake_store.store_id, fake_store.engine)
    assert query(test_db, "SELECT count(*) FROM mart.forecasts") == [(2 * HORIZON_DAYS,)]


@pytest.mark.anyio
async def test_days_the_product_could_not_be_bought_are_left_out_of_the_average(
    fake_store, test_db
):
    """Daily sales written by hand: 10 days, 3 of them not usable."""
    days = [  # (units sold, stock status, store closed), 4 Dec .. 13 Dec 2026
        (3, "in_stock", False),
        (0, "likely_out", False),  # not usable: inferred stock-out
        (2, "in_stock", False),
        (0, "out_of_stock", False),  # not usable: a snapshot said 0 in stock
        (1, "in_stock", False),
        (0, "unknown", True),  # not usable: the store was closed
        (4, "in_stock", False),
        (0, "in_stock", False),  # usable: a real day without demand
        (2, "in_stock", False),
        (5, "in_stock", False),
    ]
    store = fake_store.store_id
    with psycopg.connect(test_db.admin) as conn:  # owner: setup data without a store session
        product = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, 'p-1', 'Umbrella', 'ACTIVE') RETURNING id",
            (store,),
        ).fetchone()[0]
        variant = conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, 'v-1', 'Default', 59.90, true) RETURNING id",
            (store, product),
        ).fetchone()[0]
        for n, (units, status, closed) in enumerate(days):
            conn.execute(
                "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day, units_sold,"
                " orders, net_sales, units_returned, returns_value, stock_end, stock_status,"
                " store_closed) VALUES (%s, %s, %s, %s, %s, %s, 0, 0, 0, NULL, %s, %s)",
                (
                    store,
                    variant,
                    product,
                    date(2026, 12, 4) + timedelta(days=n),
                    units,
                    min(units, 1),
                    status,
                    closed,
                ),
            )

    assert await rebuild_forecasts(store, fake_store.engine) == HORIZON_DAYS

    # 7 usable days: (3 + 2 + 1 + 4 + 0 + 2 + 5) / 7 = 17 / 7 = 2.428571... -> 2.4286.
    # (Counting all 10 days would give 1.7.) 10 days < 455 -> little store history.
    assert query(
        test_db, "SELECT DISTINCT made_on::text, units, method, reason FROM mart.forecasts"
    ) == [("2026-12-14", D("2.4286"), "average_28", "little_store_history")]


@pytest.mark.anyio
async def test_no_daily_sales_means_no_forecasts(fake_store, test_db):
    assert await rebuild_forecasts(fake_store.store_id, fake_store.engine) == 0
    assert query(test_db, "SELECT count(*) FROM mart.forecasts") == [(0,)]


# ---- the worker ----------------------------------------------------------------


class FakeRedis:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, function, *args, **kwargs):
        self.jobs.append((function, *args, kwargs.get("_job_id")))


def test_the_forecast_job_is_registered_under_its_queue_name():
    assert forecast_store_job.__name__ == FORECAST
    assert forecast_store_job in WorkerSettings.functions


def test_the_forecast_runs_every_night_at_2_30_utc():
    (nightly,) = [c for c in WorkerSettings.cron_jobs if c.coroutine is forecast_all_stores]
    assert (nightly.hour, nightly.minute) == (2, 30)


@pytest.mark.anyio
async def test_the_nightly_job_queues_one_forecast_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await forecast_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(FORECAST, store, f"{FORECAST}:{store}")]


@pytest.mark.anyio
async def test_the_first_sync_queues_a_forecast_after_daily_sales(monkeypatch):
    """The sync itself is faked here: only the order of the steps is checked."""
    store = "11111111-1111-1111-1111-111111111111"
    steps = []

    async def fake_platform_of(store_id):
        return object()

    async def fake_sync_history(*args, **kwargs):
        steps.append("sync")
        return {}

    async def fake_daily_sales(store_id, engine):
        steps.append("daily_sales")
        return 7

    monkeypatch.setattr("app.worker.platform_of", fake_platform_of)
    monkeypatch.setattr("app.worker.get_cipher", lambda settings: None)
    monkeypatch.setattr("app.worker.webhook_url", lambda platform: None)
    monkeypatch.setattr("app.worker.sync_history", fake_sync_history)
    monkeypatch.setattr("app.worker.rebuild_daily_sales", fake_daily_sales)
    redis = FakeRedis()

    counts = await sync_store_history({"redis": redis}, store)

    assert steps == ["sync", "daily_sales"]
    assert counts["daily_sales_rows"] == 7
    # The profit decisions are queued right after (tests/test_profit_decisions_job.py).
    assert redis.jobs[0] == (FORECAST, store, f"{FORECAST}:{store}")
