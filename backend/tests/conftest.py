"""Shared test setup: a separate database, `aiaxon_test`, rebuilt from the
migrations at the start of every test run, so tests never touch dev data and
the migrations themselves are tested each time."""

import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config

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
