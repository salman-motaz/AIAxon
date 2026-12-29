"""Copy the ad results into core.ad_campaign_stats (S-6.2). Nothing is sent anywhere.

Each run reads the last COPY_DAYS full days and writes one row per campaign and day;
a row already there is updated (ad platforms correct recent days), never doubled.
Older rows stay. The demo and nightly runs use the FAKE source (app/ads/fake_meta.py),
and its is_fake=True is stored on every row.

Fake rows go ONLY into a store on platform 'demo' (final review I-6 / Minor 9): a real
store (Shopify) never gets made-up campaigns, even with ADS_PROVIDER=fake_meta.
"""

from dataclasses import asdict
from datetime import datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ads.base import AdsPlatform
from app.db import store_session

COPY_DAYS = 90  # Claude's call: enough for the ad periods an owner compares


async def copy_ad_stats(
    store_id: UUID, engine: AsyncEngine, ads: AdsPlatform, now: datetime
) -> int:
    """Returns the number of rows written. Up to yesterday (store-local): today is not over."""
    async with store_session(store_id, engine) as conn:
        store = (await conn.execute(text("SELECT timezone, platform FROM core.stores"))).one()
    last = now.astimezone(ZoneInfo(store.timezone)).date() - timedelta(days=1)
    # Outside the transaction: a real source would be a slow network call.
    stats = ads.campaigns(str(store_id), last - timedelta(days=COPY_DAYS - 1), last)
    if store.platform != "demo":
        stats = [row for row in stats if not row.is_fake]
    if not stats:
        return 0
    async with store_session(store_id, engine) as conn:
        await conn.execute(
            text(
                "INSERT INTO core.ad_campaign_stats (store_id, campaign_id, campaign_name,"
                " day, spend, impressions, clicks, results, is_fake)"
                " VALUES (:store_id, :campaign_id, :campaign_name, :day, :spend,"
                " :impressions, :clicks, :results, :is_fake)"
                " ON CONFLICT (store_id, campaign_id, day) DO UPDATE SET"
                " campaign_name = excluded.campaign_name, spend = excluded.spend,"
                " impressions = excluded.impressions, clicks = excluded.clicks,"
                " results = excluded.results, is_fake = excluded.is_fake, copied_at = now()"
            ),
            [{"store_id": store_id, **asdict(row)} for row in stats],
        )
    return len(stats)
