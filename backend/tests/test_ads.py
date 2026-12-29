"""Ads stage 1 (S-6.2, intent §11): Meta Ads READ-ONLY, with FAKE data only.

No Meta call, no token, no spending. The anti-goals tested here: the interface has no
way to write, the feature is off by default, and fake numbers always say is_fake.
"""

import inspect
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app import worker
from app.ads.base import AdsPlatform
from app.ads.fake_meta import FakeMetaAds
from app.ads.job import COPY_DAYS, copy_ad_stats
from app.ads.provider import get_ads
from app.config import Settings, get_settings
from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.stats.routes import get_now

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


def settings(provider=None) -> Settings:
    values = {"database_url": "x", "redis_url": "x", "app_env": "test"}
    if provider is not None:
        values["ads_provider"] = provider
    return Settings(**values, _env_file=None)


def test_the_interface_is_read_only():
    public = {n for n, v in vars(AdsPlatform).items() if inspect.isfunction(v) and n[0] != "_"}
    assert public == {"campaigns"}
    fake = {n for n, _ in inspect.getmembers(FakeMetaAds, inspect.isfunction) if n[0] != "_"}
    assert fake == {"campaigns"}


def test_ads_are_off_by_default(monkeypatch):
    monkeypatch.delenv("ADS_PROVIDER", raising=False)
    assert settings().ads_provider == ""
    assert get_ads(settings()) is None
    assert isinstance(get_ads(settings("fake_meta")), FakeMetaAds)
    with pytest.raises(ValueError):
        settings("meta")  # there is no real adapter: refused at start


def test_fake_stats_are_deterministic_per_store_campaign_and_day():
    first, last = date(2026, 12, 1), date(2026, 12, 7)
    rows = FakeMetaAds().campaigns("store-1", first, last)
    assert rows == FakeMetaAds().campaigns("store-1", first, last)
    keys = [(r.campaign_id, r.day) for r in rows]
    assert len(keys) == len(set(keys)) == 2 * 7  # 2 campaigns x 7 days
    assert all(r.is_fake for r in rows)
    assert all(isinstance(r.spend, Decimal) and r.spend > 0 for r in rows)
    assert all(r.impressions >= r.clicks >= r.results >= 0 for r in rows)
    # The same day is the same whatever period it is asked in; another store differs.
    one = FakeMetaAds().campaigns("store-1", last, last)
    assert one == [r for r in rows if r.day == last]
    assert FakeMetaAds().campaigns("store-2", last, last) != one
    assert FakeMetaAds().campaigns("store-1", last, first) == []


def test_the_nightly_job_is_scheduled_only_when_enabled():
    def names(provider):
        return {job.name for job in worker.cron_jobs_for(provider)}

    assert "cron:ads_stats_all_stores" not in names("")
    assert "cron:ads_stats_all_stores" in names("fake_meta")
    [job] = [j for j in worker.cron_jobs_for("fake_meta") if j.name == "cron:ads_stats_all_stores"]
    assert (job.hour, job.minute) == (3, 20)
    assert worker.ads_stats_store in worker.JOBS


@pytest.mark.anyio
async def test_a_queued_job_does_nothing_when_ads_are_off(monkeypatch):
    monkeypatch.setattr(worker, "get_settings", lambda: settings(""))
    assert await worker.ads_stats_store({}, str(uuid4())) == {"skipped": "ads_off"}


def stored(test_db, store):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT day, spend, is_fake FROM core.ad_campaign_stats WHERE store_id = %s"
            " ORDER BY day, campaign_id",
            (store,),
        ).fetchall()


def make_demo(test_db, store):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.stores SET platform = 'demo' WHERE id = %s", (store,))


async def copy(test_db, store, runs=1):
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    try:
        return [await copy_ad_stats(store, engine, FakeMetaAds(), NOW) for _ in range(runs)]
    finally:
        await engine.dispose()


@pytest.mark.anyio
async def test_the_job_copies_the_fake_stats_once_per_day(test_db, two_stores):
    make_demo(test_db, two_stores.store_a)  # fake rows only ever go to the demo store
    await copy(test_db, two_stores.store_a, runs=2)  # a second run updates, never doubles
    rows = stored(test_db, two_stores.store_a)
    assert len(rows) == 2 * COPY_DAYS
    assert rows[-1][0] == date(2026, 12, 28)  # up to yesterday: today is not over
    assert all(is_fake for _, _, is_fake in rows)
    assert stored(test_db, two_stores.store_b) == []


@pytest.mark.anyio
async def test_fake_ad_rows_never_go_into_a_real_store(test_db, two_stores):
    """Final review I-6 (c) / Minor 9: even with ADS_PROVIDER=fake_meta, a store on a
    real platform (Shopify) gets no fake campaign rows; only platform 'demo' does."""
    assert await copy(test_db, two_stores.store_a) == [0]
    assert stored(test_db, two_stores.store_a) == []
    make_demo(test_db, two_stores.store_b)
    assert await copy(test_db, two_stores.store_b) == [2 * COPY_DAYS]


def add_stat(conn, store, day, spend="10.00", campaign="c1"):
    conn.execute(
        "INSERT INTO core.ad_campaign_stats (store_id, campaign_id, campaign_name, day,"
        " spend, impressions, clicks, results, is_fake)"
        " VALUES (%s, %s, 'Campaign', %s, %s, 1000, 20, 2, true)",
        (store, campaign, day, spend),
    )


def test_store_a_cannot_read_or_write_store_b_ad_stats(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        add_stat(conn, two_stores.store_a, date(2026, 12, 1), "11.00")
        add_stat(conn, two_stores.store_b, date(2026, 12, 1), "22.00")
    with psycopg.connect(test_db.app) as conn:
        conn.execute(
            "SELECT set_config('app.current_store_id', %s, true)", (str(two_stores.store_a),)
        )
        spends = conn.execute("SELECT spend FROM core.ad_campaign_stats").fetchall()
        assert spends == [(Decimal("11.00"),)]
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            add_stat(conn, two_stores.store_b, date(2026, 12, 2))
        conn.rollback()


# ---- the Promote screen's comparison --------------------------------------------------


@pytest.fixture
def client(test_db, two_stores, log_in):
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as client:
        log_in(client, two_stores.alice)
        yield client
    app.dependency_overrides.clear()


def make_ad_period(test_db, store):
    """An ad from 12-11 to 12-13, and fake stats: 2 days inside it, 1 before."""
    with psycopg.connect(test_db.admin) as conn:
        product = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, 'p-ad', 'Bottle', 'ACTIVE') RETURNING id",
            (store,),
        ).fetchone()[0]
        period = conn.execute(
            "INSERT INTO core.ad_periods (store_id, product_id, starts_on, ends_on)"
            " VALUES (%s, %s, '2026-12-11', '2026-12-13') RETURNING id",
            (store, product),
        ).fetchone()[0]
        add_stat(conn, store, date(2026, 12, 10), "99.00")  # before the ad: not counted
        for n in range(2):
            add_stat(conn, store, date(2026, 12, 11) + timedelta(days=n), "10.10")
    return period


def compare(client, store, period, provider):
    app.dependency_overrides[get_settings] = lambda: settings(provider)
    answer = client.get(f"/stores/{store}/promote/ad-periods/{period}/compare")
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_comparison_shows_the_fake_spend_of_the_period_marked_fake(client, test_db, two_stores):
    period = make_ad_period(test_db, two_stores.store_a)
    ads = compare(client, two_stores.store_a, period, "fake_meta")["ads"]
    # 10.10 + 10.10 = 20.20 on 2 of the 3 days, exactly (Decimal, as text).
    assert ads == {
        "is_fake": True,
        "days": 3,
        "days_with_data": 2,
        "campaigns": [
            {
                "campaign_id": "c1",
                "campaign_name": "Campaign",
                "spend": "20.20",
                "impressions": 2000,
                "clicks": 40,
                "results": 4,
                "is_fake": True,
            }
        ],
    }


def test_no_ad_numbers_when_ads_are_off(client, test_db, two_stores):
    period = make_ad_period(test_db, two_stores.store_a)
    assert compare(client, two_stores.store_a, period, "")["ads"] is None
