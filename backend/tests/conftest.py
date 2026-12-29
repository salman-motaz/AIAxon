"""Shared test setup: a separate database, `aiaxon_test`, rebuilt from the
migrations at the start of every test run, so tests never touch dev data and
the migrations themselves are tested each time."""

import os
import secrets
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config

# Tests never call a real LLM, whatever the developer's .env says (app/llm/provider.py).
os.environ["LLM_PROVIDER"] = "draft"
os.environ.pop("LLM_API_KEY", None)

TEST_DATABASE = "aiaxon_test"
ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def with_database(url: str, name: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{name}"))


@pytest.fixture(scope="session")
def test_db():
    """URLs of the test database: `admin` (owner, bypasses RLS) and `app` (the API's role)."""
    admin_url = os.environ["ADMIN_DATABASE_URL"]
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {TEST_DATABASE}")

    urls = SimpleNamespace(
        admin=with_database(admin_url, TEST_DATABASE),
        app=with_database(os.environ["DATABASE_URL"], TEST_DATABASE),
    )
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", urls.admin)
    command.upgrade(config, "head")
    return urls


@pytest.fixture
def log_in(test_db):
    """log_in(client, account_id): log a TestClient in as that account.

    Saves a real session row (as app/login/sessions.py does) and gives the client
    its cookie, so the request goes through the real `current_account_id`.
    """
    from app.login.sessions import COOKIE_NAME, hash_token

    def log_in_as(client, account_id):
        token = secrets.token_urlsafe(32)
        with psycopg.connect(test_db.admin) as conn:
            conn.execute(
                "INSERT INTO core.sessions (token_hash, account_id, expires_at)"
                " VALUES (%s, %s, now() + interval '1 day')",
                (hash_token(token), account_id),
            )
        client.cookies.set(COOKIE_NAME, token)

    return log_in_as


@pytest.fixture
def two_stores(test_db):
    """Store A with member Alice, store B with member Bob. Removed after the test."""
    data = SimpleNamespace(store_a=uuid4(), store_b=uuid4(), alice=uuid4(), bob=uuid4())
    with psycopg.connect(test_db.admin) as conn:  # owner: inserts without a store session
        conn.execute(
            "INSERT INTO core.accounts (id, email)"
            " VALUES (%s, 'alice@example.com'), (%s, 'bob@example.com')",
            (data.alice, data.bob),
        )
        conn.execute(
            "INSERT INTO core.stores (id, platform, platform_store_id, name) VALUES"
            " (%s, 'shopify', 'store-a.myshopify.com', 'Store A'),"
            " (%s, 'shopify', 'store-b.myshopify.com', 'Store B')",
            (data.store_a, data.store_b),
        )
        conn.execute(
            "INSERT INTO core.store_members (store_id, account_id) VALUES (%s, %s), (%s, %s)",
            (data.store_a, data.alice, data.store_b, data.bob),
        )
    yield data
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("TRUNCATE core.stores, core.accounts CASCADE")  # and every table under them


@pytest.fixture
async def fake_store(test_db):
    """A connected Shopify store whose Shopify is faked (tests/shopify_fixtures.py).

    s.run(now=...) runs the history sync; s.shopify holds the fake store's data,
    which a test can change before the next sync. Removed after the test.
    """
    from datetime import UTC, datetime, timedelta

    import httpx2
    from cryptography.fernet import Fernet
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    from app.crypto import TokenCipher
    from app.db import sqlalchemy_url
    from app.platforms.base import AccessGrant
    from app.platforms.shopify import ShopifyPlatform
    from app.stores.service import save_connected_store
    from app.sync.runs import sync_history
    from tests import shopify_fixtures as fx

    now = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    with psycopg.connect(test_db.admin) as conn:
        account = conn.execute(
            "INSERT INTO core.accounts (email) VALUES ('sync@example.com') RETURNING id"
        ).fetchone()[0]
    cipher = TokenCipher(Fernet.generate_key().decode())
    grant = AccessGrant(fx.TOKEN, "read_orders", now + timedelta(days=3650))
    store_id = await save_connected_store(
        engine, cipher, account, "shopify", "aiaxon-dev.myshopify.com", grant
    )
    shopify = fx.FakeShopify(*fx.catalog_and_orders())
    platform = ShopifyPlatform("id", fx.CLIENT_SECRET, "", httpx2.MockTransport(shopify.handler))

    async def run(now=now, webhook_url=None):
        return await sync_history(store_id, engine, cipher, platform, now, webhook_url)

    yield SimpleNamespace(
        store_id=store_id,
        shopify=shopify,
        platform=platform,
        engine=engine,
        cipher=cipher,
        run=run,
        now=now,
        account=account,
    )
    await engine.dispose()
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("TRUNCATE core.stores, core.accounts CASCADE")
