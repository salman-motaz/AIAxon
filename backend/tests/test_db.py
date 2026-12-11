"""app/db.py: the session helpers the API uses set the store correctly."""

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import account_session, sqlalchemy_url, store_session


@pytest.fixture
async def engine(test_db):
    engine = create_async_engine(sqlalchemy_url(test_db.app))
    yield engine
    await engine.dispose()


@pytest.mark.anyio
async def test_store_session_sees_only_its_store(engine, two_stores):
    async with store_session(two_stores.store_b, engine) as conn:
        result = await conn.execute(text("SELECT id FROM core.stores"))
        assert set(result.scalars()) == {two_stores.store_b}


@pytest.mark.anyio
async def test_next_session_on_same_pool_does_not_keep_the_store(engine, two_stores):
    async with store_session(two_stores.store_a, engine):
        pass
    async with engine.connect() as conn:  # likely the same pooled connection
        result = await conn.execute(text("SELECT id FROM core.stores"))
        assert list(result.scalars()) == []


@pytest.mark.anyio
async def test_account_session_lists_the_accounts_stores(engine, two_stores):
    async with account_session(two_stores.bob, engine) as conn:
        result = await conn.execute(text("SELECT id FROM core.stores"))
        assert set(result.scalars()) == {two_stores.store_b}
