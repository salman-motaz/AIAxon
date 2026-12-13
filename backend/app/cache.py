"""Redis connection, one per request (simple, and safe with any event loop)."""

from collections.abc import AsyncIterator
from typing import Annotated

import redis.asyncio as redis
from fastapi import Depends

from app.config import Settings, get_settings


async def get_redis(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AsyncIterator[redis.Redis]:
    client = redis.from_url(settings.redis_url, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()
