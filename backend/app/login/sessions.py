"""Sessions: what keeps a person logged in between requests.

After login the browser gets a long random token in a cookie and sends it back
with every request. The database keeps only the token's SHA-256, so a copy of
the database does not give working sessions. (A plain SHA-256 is enough here,
unlike passwords: the token is 256 random bits, so it cannot be guessed.)

The cookie is HttpOnly (page scripts cannot read it) and SameSite=Lax (other
sites cannot make the browser send it with their forms).
"""

import hashlib
import secrets
from datetime import timedelta
from uuid import UUID

from fastapi import Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import Settings

COOKIE_NAME = "aiaxon_session"
LIFETIME = timedelta(days=30)


def hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def create_session(conn: AsyncConnection, account_id: UUID) -> str:
    """Save a new session for the account and return its token (for the cookie only)."""
    token = secrets.token_urlsafe(32)
    # Housekeeping: the account's expired sessions are no longer useful.
    await conn.execute(
        text("DELETE FROM core.sessions WHERE account_id = :account AND expires_at <= now()"),
        {"account": account_id},
    )
    await conn.execute(
        text(
            "INSERT INTO core.sessions (token_hash, account_id, expires_at)"
            " VALUES (:token_hash, :account, now() + :lifetime)"
        ),
        {"token_hash": hash_token(token), "account": account_id, "lifetime": LIFETIME},
    )
    return token


async def account_for_token(conn: AsyncConnection, token: str) -> UUID | None:
    """The logged-in account, or None when the token is unknown or expired."""
    return await conn.scalar(
        text("SELECT account_id FROM core.sessions WHERE token_hash = :h AND expires_at > now()"),
        {"h": hash_token(token)},
    )


async def delete_session(conn: AsyncConnection, token: str) -> None:
    await conn.execute(
        text("DELETE FROM core.sessions WHERE token_hash = :h"), {"h": hash_token(token)}
    )


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(LIFETIME.total_seconds()),
        path="/",
        httponly=True,
        samesite="lax",
        # Secure = HTTPS only. Local development runs on plain http, so only in production.
        secure=settings.app_env == "production",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
    )
