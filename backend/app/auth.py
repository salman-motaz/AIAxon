"""Who is asking. TEMPORARY: a fake login for development and tests only.

M-1.1 (Moataz) replaces `current_account_id` with the real login (email +
password, Google). Everything else depends only on this function, so nothing
else changes then. In production it refuses every request until then.
"""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings, get_settings
from app.db import get_engine


async def current_account_id(
    settings: Annotated[Settings, Depends(get_settings)],
    engine: Annotated[AsyncEngine, Depends(get_engine)],
) -> UUID:
    if settings.app_env == "production":
        raise HTTPException(501, "login_not_built_yet")
    # Development / tests: always the same developer account, created on first use.
    async with engine.begin() as conn:
        result = await conn.execute(
            text(
                "INSERT INTO core.accounts (email) VALUES (:email)"
                " ON CONFLICT ((lower(email))) DO UPDATE SET email = EXCLUDED.email"
                " RETURNING id"
            ),
            {"email": settings.dev_account_email},
        )
        return result.scalar_one()
