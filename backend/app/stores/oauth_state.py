"""The OAuth `state`: a random one-time value that ties the platform's redirect
back to the owner who started the connection (protects against CSRF).

Kept in Redis for 10 minutes and deleted on first use, so it can't be replayed.
"""

import json
import secrets
from uuid import UUID

import redis.asyncio as redis

TTL_SECONDS = 600
PREFIX = "oauth_state:"


async def create_state(client: redis.Redis, platform: str, account_id: UUID, store_id: str) -> str:
    state = secrets.token_urlsafe(32)
    value = json.dumps({"platform": platform, "account_id": str(account_id), "store_id": store_id})
    await client.set(PREFIX + state, value, ex=TTL_SECONDS)
    return state


async def take_state(client: redis.Redis, state: str) -> dict | None:
    """Return what was saved for this state and delete it, or None if unknown / used / expired."""
    if not state:
        return None
    value = await client.getdel(PREFIX + state)
    return json.loads(value) if value else None


# ---- After Shopify's callback: a connection waiting for the website to finish it ----
# The callback arrives on PUBLIC_BASE_URL without the login cookie, so it cannot tell who
# the browser belongs to. It parks the result here under a new random id and sends the
# browser to the website, which finishes as the logged-in account (stores/routes.py).

PENDING_TTL_SECONDS = 300
PENDING_PREFIX = "pending_connect:"


async def save_pending(client: redis.Redis, pending: dict) -> str:
    pending_id = secrets.token_urlsafe(32)
    await client.set(PENDING_PREFIX + pending_id, json.dumps(pending), ex=PENDING_TTL_SECONDS)
    return pending_id


async def take_pending(client: redis.Redis, pending_id: str) -> dict | None:
    """Return the pending connection and delete it, or None if unknown / used / expired."""
    if not pending_id:
        return None
    value = await client.getdel(PENDING_PREFIX + pending_id)
    return json.loads(value) if value else None
