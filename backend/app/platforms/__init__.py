"""Which store platforms the system can connect to."""

from typing import Annotated

from fastapi import Depends, HTTPException

from app.config import Settings, get_settings
from app.platforms.base import StorePlatform
from app.platforms.shopify import ShopifyPlatform


def get_platforms(settings: Annotated[Settings, Depends(get_settings)]) -> dict[str, StorePlatform]:
    platforms: dict[str, StorePlatform] = {}
    if settings.shopify_client_id and settings.shopify_client_secret:
        platforms["shopify"] = ShopifyPlatform(
            settings.shopify_client_id,
            settings.shopify_client_secret.get_secret_value(),
            settings.shopify_scopes,
        )
    return platforms


def platform_or_404(name: str, platforms: dict[str, StorePlatform]) -> StorePlatform:
    if name not in platforms:
        raise HTTPException(404, "unknown_or_unconfigured_platform")
    return platforms[name]
