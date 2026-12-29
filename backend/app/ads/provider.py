"""Which ad source is configured (setting ADS_PROVIDER). Empty = the feature is off."""

from app.ads.base import AdsPlatform
from app.ads.fake_meta import FakeMetaAds
from app.config import Settings


def get_ads(settings: Settings) -> AdsPlatform | None:
    if settings.ads_provider == "fake_meta":
        return FakeMetaAds()  # FAKE; there is no real adapter
    return None
