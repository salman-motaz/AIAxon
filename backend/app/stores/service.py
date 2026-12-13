"""Connected stores and their access tokens.

Tokens are stored only encrypted (app/crypto.py), inside the store's own session,
and are never logged. `access_token_for` renews an expiring token when needed.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.crypto import TokenCipher
from app.db import account_session, store_session
from app.platforms.base import AccessGrant, StorePlatform

RENEW_BEFORE = timedelta(minutes=5)  # renew a little before the token actually expires


class StoreAlreadyConnected(Exception):
    """Another account already connected this store (joining it is M-1.2, invitations)."""


class ReconnectNeeded(Exception):
    """The refresh token expired or was revoked: the owner must connect the store again."""


async def save_grant(
    conn: AsyncConnection, cipher: TokenCipher, store_id: UUID, grant: AccessGrant
):
    await conn.execute(
        text("""
            INSERT INTO core.store_credentials (store_id, access_token_encrypted,
                access_token_expires_at, refresh_token_encrypted, refresh_token_expires_at, scopes)
            VALUES (:store_id, :access, :access_expires, :refresh, :refresh_expires, :scopes)
            ON CONFLICT (store_id) DO UPDATE SET
                access_token_encrypted = EXCLUDED.access_token_encrypted,
                access_token_expires_at = EXCLUDED.access_token_expires_at,
                refresh_token_encrypted = EXCLUDED.refresh_token_encrypted,
                refresh_token_expires_at = EXCLUDED.refresh_token_expires_at,
                scopes = EXCLUDED.scopes,
                updated_at = now()
        """),
        {
            "store_id": store_id,
            "access": cipher.encrypt(grant.access_token),
            "access_expires": grant.expires_at,
            "refresh": cipher.encrypt(grant.refresh_token) if grant.refresh_token else None,
            "refresh_expires": grant.refresh_expires_at,
            "scopes": grant.scopes,
        },
    )


async def save_connected_store(
    engine: AsyncEngine,
    cipher: TokenCipher,
    account_id: UUID,
    platform: str,
    platform_store_id: str,
    grant: AccessGrant,
) -> UUID:
    """Create the store + membership on first connect, or renew its tokens on reconnect."""
    async with account_session(account_id, engine) as conn:
        existing = await conn.scalar(
            text("SELECT id FROM core.stores WHERE platform = :p AND platform_store_id = :s"),
            {"p": platform, "s": platform_store_id},
        )
    store_id = existing or uuid4()
    try:
        async with store_session(store_id, engine) as conn:
            if not existing:
                await conn.execute(
                    text(
                        "INSERT INTO core.stores (id, platform, platform_store_id, name)"
                        " VALUES (:id, :p, :s, :s)"  # real name comes with the sync (S-1.3)
                    ),
                    {"id": store_id, "p": platform, "s": platform_store_id},
                )
                await conn.execute(
                    text("INSERT INTO core.store_members (store_id, account_id) VALUES (:s, :a)"),
                    {"s": store_id, "a": account_id},
                )
            else:
                # Reconnecting after the owner removed the app: sync again.
                await conn.execute(
                    text("UPDATE core.stores SET disconnected_at = NULL WHERE id = :id"),
                    {"id": store_id},
                )
            await save_grant(conn, cipher, store_id, grant)
    except IntegrityError:
        # The unique (platform, platform_store_id) row exists but RLS hides it: another account's.
        raise StoreAlreadyConnected(platform_store_id) from None
    return store_id


async def access_token_for(
    store_id: UUID,
    engine: AsyncEngine,
    cipher: TokenCipher,
    platform: StorePlatform,
    now: datetime | None = None,
) -> str:
    """A valid access token for calling the platform, renewed first if it is about to expire."""
    now = now or datetime.now(UTC)
    async with store_session(store_id, engine) as conn:
        # FOR UPDATE: two jobs renewing at once would each rotate the refresh token.
        row = (
            (
                await conn.execute(
                    text("""
                    SELECT c.*, s.platform_store_id FROM core.store_credentials c
                    JOIN core.stores s ON s.id = c.store_id
                    FOR UPDATE OF c
                """)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise ReconnectNeeded("no credentials")
        expires = row["access_token_expires_at"]
        if expires is None or expires - RENEW_BEFORE > now:
            return cipher.decrypt(row["access_token_encrypted"])
        refresh_expires = row["refresh_token_expires_at"]
        if row["refresh_token_encrypted"] is None or (refresh_expires and refresh_expires <= now):
            raise ReconnectNeeded("refresh token expired")
        grant = await platform.refresh(
            row["platform_store_id"], cipher.decrypt(row["refresh_token_encrypted"])
        )
        await save_grant(conn, cipher, store_id, grant)
        return grant.access_token
