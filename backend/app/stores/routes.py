"""Connecting an online store: the owner is sent to the platform to approve
access, and comes back to /stores/callback/<platform>.

Error details are codes (e.g. "invalid_store"), not sentences: the website
translates them (i18n), so no UI text is written here.
"""

from typing import Annotated
from uuid import UUID

import redis.asyncio as redis
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import current_account_id
from app.cache import get_redis
from app.config import Settings, get_settings
from app.crypto import TokenCipher, get_cipher
from app.db import account_session, get_engine
from app.platforms import get_platforms, platform_or_404
from app.platforms.base import InvalidCallback, PlatformAuthError, StorePlatform
from app.stores.oauth_state import create_state, take_state
from app.stores.service import StoreAlreadyConnected, save_connected_store

router = APIRouter(prefix="/stores", tags=["stores"])

Account = Annotated[UUID, Depends(current_account_id)]
Platforms = Annotated[dict[str, StorePlatform], Depends(get_platforms)]
Redis = Annotated[redis.Redis, Depends(get_redis)]
Engine = Annotated[AsyncEngine, Depends(get_engine)]


def callback_url(settings: Settings, platform: str) -> str:
    if not settings.public_base_url:
        raise HTTPException(503, "public_base_url_not_set")
    return f"{settings.public_base_url.rstrip('/')}/stores/callback/{platform}"


@router.get("/connect/{platform_name}")
async def connect_store(
    platform_name: str,
    store: str,  # what the owner typed, e.g. "aiaxon-dev" or "aiaxon-dev.myshopify.com"
    account_id: Account,
    platforms: Platforms,
    redis_client: Redis,
    settings: Annotated[Settings, Depends(get_settings)],
) -> RedirectResponse:
    platform = platform_or_404(platform_name, platforms)
    try:
        store_id = platform.normalize_store_id(store)
    except ValueError:
        raise HTTPException(400, "invalid_store") from None
    state = await create_state(redis_client, platform.name, account_id, store_id)
    url = platform.authorization_url(store_id, state, callback_url(settings, platform.name))
    return RedirectResponse(url, status_code=302)


@router.get("/callback/{platform_name}")
async def store_callback(
    platform_name: str,
    request: Request,
    account_id: Account,
    platforms: Platforms,
    redis_client: Redis,
    engine: Engine,
    cipher: Annotated[TokenCipher, Depends(get_cipher)],
) -> dict:
    platform = platform_or_404(platform_name, platforms)
    params = dict(request.query_params)
    try:
        platform.verify_callback(params)
    except InvalidCallback:
        raise HTTPException(400, "invalid_callback") from None

    saved = await take_state(redis_client, params.get("state", ""))
    if (
        saved is None
        or saved["platform"] != platform.name
        or saved["account_id"] != str(account_id)  # the same person who started it
        or saved["store_id"] != platform.normalize_store_id(params.get("shop", ""))
    ):
        raise HTTPException(400, "invalid_state")

    try:
        grant = await platform.exchange_code(saved["store_id"], params["code"])
    except PlatformAuthError:
        raise HTTPException(502, "platform_refused") from None
    try:
        store_uuid = await save_connected_store(
            engine, cipher, account_id, platform.name, saved["store_id"], grant
        )
    except StoreAlreadyConnected:
        raise HTTPException(409, "store_already_connected") from None
    # The website (F-0.3) will turn this into a redirect to the store's page.
    return {"connected": True, "store_id": str(store_uuid), "store": saved["store_id"]}


@router.get("")
async def list_my_stores(account_id: Account, engine: Engine) -> list[dict]:
    async with account_session(account_id, engine) as conn:
        rows = await conn.execute(
            text(
                "SELECT id, platform, platform_store_id, name, created_at"
                " FROM core.stores ORDER BY created_at"
            )
        )
        return [dict(row) for row in rows.mappings()]
