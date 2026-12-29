"""Which StoreWriter changes a given store (a FastAPI dependency; tests replace it).

demo    -> DemoWriter (FAKE: our own rows).
shopify -> ShopifyWriter with the store's token, decrypted only when a call needs it
           (app/stores/service.py renews it if it is about to expire; never logged).
"""

from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncEngine

from app.actions.executor import StoreRow, WriterFor
from app.config import Settings, get_settings
from app.crypto import get_cipher
from app.platforms import get_platforms
from app.platforms.base import StorePlatform, StoreWriter
from app.stores.service import access_token_for


def get_writer_for(
    settings: Annotated[Settings, Depends(get_settings)],
    platforms: Annotated[dict[str, StorePlatform], Depends(get_platforms)],
) -> WriterFor:
    def writer_for(store: StoreRow, engine: AsyncEngine) -> StoreWriter | None:
        platform = platforms.get(store.platform)
        if platform is None:
            return None  # e.g. Shopify's app keys are not set
        if store.platform == "demo":
            return platform.writer(store.id, engine)  # type: ignore[attr-defined]
        cipher = get_cipher(settings)  # RuntimeError without TOKEN_ENCRYPTION_KEY

        async def token() -> str:
            return await access_token_for(store.id, engine, cipher, platform)

        return platform.writer(store.platform_store_id, token)  # type: ignore[attr-defined]

    return writer_for
