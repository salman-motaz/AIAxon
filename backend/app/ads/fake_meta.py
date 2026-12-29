"""FAKE Meta Ads. No network, no token, no account, no money.

Two made-up campaigns per store with made-up daily results. The numbers come from a
hash of (account, campaign, day), so the same day always shows the same numbers, on
every run and whatever period is asked. Every row has is_fake=True.
"""

from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256

from app.ads.base import CampaignStats

CAMPAIGNS = (("fake-1", "FAKE campaign 1"), ("fake-2", "FAKE campaign 2"))


class FakeMetaAds:
    """FAKE: an AdsPlatform that invents its numbers. Read-only like the protocol."""

    def campaigns(self, account: str, first: date, last: date) -> list[CampaignStats]:
        rows = []
        day = first
        while day <= last:
            rows += [_stats(account, campaign, name, day) for campaign, name in CAMPAIGNS]
            day += timedelta(days=1)
        return rows


def _stats(account: str, campaign: str, name: str, day: date) -> CampaignStats:
    seed = sha256(f"{account}|{campaign}|{day.isoformat()}".encode()).digest()

    def pick(at: int, low: int, high: int) -> int:
        return low + int.from_bytes(seed[at : at + 4]) % (high - low + 1)

    impressions = pick(4, 500, 5000)
    clicks = impressions * pick(8, 5, 30) // 1000  # 0.5% - 3%
    return CampaignStats(
        campaign_id=campaign,
        campaign_name=name,
        day=day,
        spend=Decimal(pick(0, 1000, 6000)).scaleb(-2),  # 10.00 - 60.00, in agorot
        impressions=impressions,
        clicks=clicks,
        results=clicks * pick(12, 0, 100) // 1000,  # up to 10% of clicks
        is_fake=True,
    )
