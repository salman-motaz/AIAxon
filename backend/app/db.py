"""Database access. Store data is read and written only inside a store session.

Row-Level Security in PostgreSQL filters every query by the store that the
current transaction is set to. The setting lives only until the transaction
ends, so a pooled connection never carries one store's setting into the next
request.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from app.config import get_settings


def sqlalchemy_url(url: str) -> str:
    """postgresql://... -> postgresql+psycopg://... (tells SQLAlchemy to use psycopg 3)."""
    return url.replace("postgresql://", "postgresql+psycopg://", 1)


@lru_cache
def get_engine() -> AsyncEngine:
    return create_async_engine(sqlalchemy_url(get_settings().database_url))


@asynccontextmanager
async def _session(
    setting: str, value: UUID, engine: AsyncEngine | None
) -> AsyncIterator[AsyncConnection]:
    async with (engine or get_engine()).begin() as conn:  # one transaction, committed at the end
        # is_local = true: the setting disappears when the transaction ends.
        await conn.execute(
            text("SELECT set_config(:setting, :value, true)"),
            {"setting": setting, "value": str(value)},
        )
        yield conn


def store_session(store_id: UUID, engine: AsyncEngine | None = None):
    """Work on one store: queries see and change only this store's rows.

    It does not check who is asking. Checking that the logged-in account is a
    member of the store is the caller's job (login, M-1.1).
    """
    return _session("app.current_store_id", store_id, engine)


def account_session(account_id: UUID, engine: AsyncEngine | None = None):
    """Before a store is chosen: the account sees only its own memberships and stores."""
    return _session("app.current_account_id", account_id, engine)
