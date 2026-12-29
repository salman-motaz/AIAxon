"""What the app may ask an ad platform (S-6.2, intent §11 stage 1): read results.

The protocol has ONE method and it only reads. Creating, changing, pausing or paying
for an ad is stage 2, which is out of scope: there is no method for it, so no code
can call one by mistake (tests/test_ads.py checks this).
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


@dataclass(frozen=True)
class CampaignStats:
    """One campaign on one day."""

    campaign_id: str
    campaign_name: str
    day: date
    spend: Decimal  # money spent that day, in the store's currency
    impressions: int  # times the ad was shown
    clicks: int
    results: int  # what the campaign is meant to get (e.g. purchases), as reported
    is_fake: bool  # True: made-up numbers, never to be shown as real


class AdsPlatform(Protocol):
    def campaigns(self, account: str, first: date, last: date) -> list[CampaignStats]:
        """Every campaign's results per day, `first` to `last` (both included)."""
        ...
