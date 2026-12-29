"""Which store platforms the system knows.

'shopify' when its app keys are set. 'demo' (FAKE, app/platforms/demo.py) always:
it only changes our own rows, for the local demo store. It cannot be connected,
synced or sent webhooks (platform_or_404 refuses it), only written to by the executor.
"""

from typing import Annotated

from fastapi import Depends, HTTPException

from app.config import Settings, get_settings
from app.platforms.base import StorePlatform
from app.platforms.demo import DemoPlatform
from app.platforms.shopify import ShopifyPlatform


def get_platforms(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, StorePlatform]:
    platforms: dict[str, StorePlatform] = {"demo": DemoPlatform()}  # type: ignore[dict-item]
    if settings.shopify_client_id and settings.shopify_client_secret:
        platforms["shopify"] = ShopifyPlatform(
            settings.shopify_client_id,
            settings.shopify_client_secret.get_secret_value(),
            settings.requested_shopify_scopes(),
        )
    return platforms


def is_connectable(platform: object) -> bool:
    """Connected with OAuth and synced from the platform (False for the demo platform)."""
    return getattr(platform, "connectable", False)


def platform_or_404(name: str, platforms: dict[str, StorePlatform]) -> StorePlatform:
    """A platform that can be connected / sends webhooks; 404 for unknown ones and 'demo'."""
    if name not in platforms or not is_connectable(platforms[name]):
        raise HTTPException(404, "unknown_or_unconfigured_platform")
    return platforms[name]
