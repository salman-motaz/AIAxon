"""AIAxon API entry point."""

from typing import Annotated

import psycopg
import redis.asyncio as redis
from fastapi import Depends, FastAPI, Response, status
from redis.exceptions import RedisError

from app.config import Settings, get_settings
from app.costs.routes import router as costs_router
from app.costs.shipping_routes import router as shipping_cost_router
from app.decisions.routes import router as decisions_router
from app.login.routes import router as login_router
from app.members.routes import router as members_router
from app.profit.routes import router as profit_router
from app.stats.routes import router as stats_router
from app.stores.routes import router as stores_router
from app.webhooks.routes import router as webhooks_router

app = FastAPI(title="AIAxon API")
app.include_router(login_router)
app.include_router(stores_router)
app.include_router(webhooks_router)
app.include_router(decisions_router)
app.include_router(members_router)
app.include_router(stats_router)
app.include_router(costs_router)
app.include_router(shipping_cost_router)
app.include_router(profit_router)


async def database_is_up(database_url: str) -> bool:
    try:
        async with await psycopg.AsyncConnection.connect(database_url, connect_timeout=2) as conn:
            await conn.execute("SELECT 1")
        return True
    except psycopg.Error:
        # Don't log the error: it can include the connection string with the password.
        return False


async def redis_is_up(redis_url: str) -> bool:
    client = redis.from_url(redis_url, socket_connect_timeout=2)
    try:
        return bool(await client.ping())
    except RedisError:
        return False
    finally:
        await client.aclose()


@app.get("/health")
async def health(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> dict:
    """Is the API up, and can it reach the database and Redis?

    200 when everything is reachable, 503 when something is not.
    """
    checks = {
        "database": await database_is_up(settings.database_url),
        "redis": await redis_is_up(settings.redis_url),
    }
    all_up = all(checks.values())
    if not all_up:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ok" if all_up else "error",
        **{name: "ok" if up else "error" for name, up in checks.items()},
    }
