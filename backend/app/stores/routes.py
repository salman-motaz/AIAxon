"""Connecting an online store: the owner is sent to the platform to approve
access, comes back to /stores/callback/<platform>, and the website finishes it
with POST /stores/connect/finish (see store_callback for why two steps).

Error details are codes (e.g. "invalid_store"), not sentences: the website
translates them (i18n), so no UI text is written here.
"""

from typing import Annotated
from uuid import UUID

import redis.asyncio as redis
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth import current_account_id
from app.cache import get_redis
from app.config import Settings, get_settings
from app.crypto import TokenCipher, get_cipher
from app.db import account_session, get_engine, store_session
from app.jobs import JobQueue, get_job_queue, queue_history_sync
from app.platforms import get_platforms, platform_or_404
from app.platforms.base import InvalidCallback, PlatformAuthError, StorePlatform
from app.stores.oauth_state import create_state, save_pending, take_pending, take_state
from app.stores.service import StoreAlreadyConnected, save_connected_store

router = APIRouter(prefix="/stores", tags=["stores"])

Account = Annotated[UUID, Depends(current_account_id)]
Platforms = Annotated[dict[str, StorePlatform], Depends(get_platforms)]
Redis = Annotated[redis.Redis, Depends(get_redis)]
Engine = Annotated[AsyncEngine, Depends(get_engine)]
Queue = Annotated[JobQueue, Depends(get_job_queue)]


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
    platforms: Platforms,
    redis_client: Redis,
    settings: Annotated[Settings, Depends(get_settings)],
) -> RedirectResponse:
    """Step 1 of 2: Shopify sends the browser back here, on PUBLIC_BASE_URL (ngrok).

    The website's login cookie is not sent here (another address), so we cannot
    tell whose browser this is. Trusting only the state would let an attacker
    start a connection on their own account, send the Shopify link to a victim,
    and get the victim's store once the victim approves. So nothing is connected
    here: the result is parked under a new random id and the browser goes to the
    website, which finishes it as the logged-in account (finish_connect below).
    """
    platform = platform_or_404(platform_name, platforms)
    params = dict(request.query_params)
    app_url = settings.app_base_url.rstrip("/")
    try:
        platform.verify_callback(params)  # really from Shopify
    except InvalidCallback:
        return RedirectResponse(f"{app_url}/?connect_error=invalid_callback", status_code=302)
    saved = await take_state(redis_client, params.get("state", ""))  # used once
    if (
        saved is None
        or saved["platform"] != platform.name
        or saved["store_id"] != platform.normalize_store_id(params["shop"])
    ):
        return RedirectResponse(f"{app_url}/?connect_error=invalid_callback", status_code=302)
    pending_id = await save_pending(redis_client, {**saved, "code": params["code"]})
    return RedirectResponse(f"{app_url}/?connect={pending_id}", status_code=302)


class FinishConnect(BaseModel):
    id: str


@router.post("/connect/finish")
async def finish_connect(
    body: FinishConnect,
    account_id: Account,
    platforms: Platforms,
    redis_client: Redis,
    engine: Engine,
    cipher: Annotated[TokenCipher, Depends(get_cipher)],
    queue: Queue,
) -> dict:
    """Step 2 of 2: the website, logged in, finishes the connection it was sent back with.

    Only the account that started the connection can finish it. The pending item is
    deleted on the first try, even a refused one, so it can never be tried again.
    """
    pending = await take_pending(redis_client, body.id)
    if pending is None or pending["account_id"] != str(account_id):
        raise HTTPException(400, "invalid_state")
    platform = platform_or_404(pending["platform"], platforms)
    try:
        grant = await platform.exchange_code(pending["store_id"], pending["code"])
    except PlatformAuthError:
        raise HTTPException(502, "platform_refused") from None
    try:
        store_uuid = await save_connected_store(
            engine, cipher, account_id, platform.name, pending["store_id"], grant
        )
    except StoreAlreadyConnected:
        raise HTTPException(409, "store_already_connected") from None
    # First connection (or reconnect): copy 12 months of history in the background.
    await queue_history_sync(queue, store_uuid)
    return {"connected": True, "store_id": str(store_uuid), "store": pending["store_id"]}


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


async def member_store_or_404(account_id: UUID, store_id: UUID, engine: AsyncEngine) -> None:
    """The account may work on this store only if it is a member (RLS shows only its stores)."""
    async with account_session(account_id, engine) as conn:
        found = await conn.scalar(
            text("SELECT 1 FROM core.stores WHERE id = :id"), {"id": store_id}
        )
    if not found:
        raise HTTPException(404, "store_not_found")


@router.post("/{store_id}/sync", status_code=202)
async def start_history_sync(
    store_id: UUID, account_id: Account, engine: Engine, queue: Queue
) -> dict:
    """Copy the store's history again (safe to repeat: nothing is duplicated)."""
    await member_store_or_404(account_id, store_id, engine)
    await queue_history_sync(queue, store_id)
    return {"queued": True}


@router.get("/{store_id}/sync")
async def list_syncs(store_id: UUID, account_id: Account, engine: Engine) -> list[dict]:
    """The store's last syncs, newest first: status, counts, error."""
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        rows = await conn.execute(
            text(
                "SELECT id, kind, status, orders_since, started_at, finished_at, counts, error"
                " FROM core.sync_runs ORDER BY started_at DESC LIMIT 10"
            )
        )
        return [dict(row) for row in rows.mappings()]
