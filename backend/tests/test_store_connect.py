"""Connecting a store end to end (S-1.1): connect -> Shopify -> callback -> saved.

Real database (aiaxon_test) and Redis; only Shopify's token endpoint is faked.
"""

import hashlib
import hmac
import logging
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx2
import psycopg
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.crypto import TokenCipher
from app.db import get_engine, sqlalchemy_url
from app.jobs import SYNC_HISTORY, get_job_queue
from app.main import app
from app.platforms import get_platforms
from app.platforms.base import AccessGrant
from app.platforms.shopify import ShopifyPlatform
from app.stores.service import ReconnectNeeded, access_token_for, save_connected_store

SECRET = "test-client-secret"
ACCESS = "shpat_TOP_SECRET_ACCESS"
REFRESH = "shprt_TOP_SECRET_REFRESH"
KEY = Fernet.generate_key().decode()


def token_endpoint(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "access_token": ACCESS,
            "scope": "read_products,read_orders",
            "expires_in": 3600,
            "refresh_token": REFRESH,
            "refresh_token_expires_in": 7776000,
        },
    )


class FakeQueue:
    """Records jobs instead of putting them in Redis, where the dev worker would run them."""

    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, function, *args, **kwargs):
        self.jobs.append((function, *args))


@pytest.fixture
def queue():
    return FakeQueue()


@pytest.fixture
def client(test_db, queue):
    settings = get_settings().model_copy(
        update={
            "app_env": "test",
            "public_base_url": "https://api.example",
            "token_encryption_key": SecretStr(KEY),
            "dev_account_email": "owner@example.com",
        }
    )
    platform = ShopifyPlatform(
        "client-id", SECRET, "read_products,read_orders", httpx2.MockTransport(token_endpoint)
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_platforms] = lambda: {"shopify": platform}
    app.dependency_overrides[get_job_queue] = lambda: queue
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("TRUNCATE core.stores, core.accounts CASCADE")


def start_connect(client, store="aiaxon-dev"):
    response = client.get(f"/stores/connect/shopify?store={store}", follow_redirects=False)
    assert response.status_code == 302
    return parse_qs(urlsplit(response.headers["location"]).query)["state"][0]


def callback(client, state, shop="aiaxon-dev.myshopify.com", secret=SECRET):
    params = {
        "code": "one-time-code",
        "shop": shop,
        "state": state,
        "timestamp": str(int(time.time())),
    }
    message = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    params["hmac"] = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return client.get("/stores/callback/shopify", params=params)


def test_connect_redirects_to_shopify_with_our_callback(client):
    response = client.get("/stores/connect/shopify?store=aiaxon-dev", follow_redirects=False)
    target = urlsplit(response.headers["location"])
    assert target.netloc == "aiaxon-dev.myshopify.com"
    assert parse_qs(target.query)["redirect_uri"] == ["https://api.example/stores/callback/shopify"]


def test_connect_refuses_a_non_shopify_address(client):
    response = client.get("/stores/connect/shopify?store=evil.com", follow_redirects=False)
    assert response.status_code == 400 and response.json()["detail"] == "invalid_store"


def test_full_connection_saves_store_member_and_encrypted_tokens(client, test_db, caplog):
    caplog.set_level(logging.DEBUG)  # capture every log line of the whole flow

    response = callback(client, start_connect(client))

    assert response.status_code == 200, response.text
    store_id = response.json()["store_id"]
    assert [s["platform_store_id"] for s in client.get("/stores").json()] == [
        "aiaxon-dev.myshopify.com"
    ]

    with psycopg.connect(test_db.admin) as conn:
        access, refresh = conn.execute(
            "SELECT access_token_encrypted, refresh_token_encrypted FROM core.store_credentials"
            " WHERE store_id = %s",
            (store_id,),
        ).fetchone()
    assert ACCESS.encode() not in bytes(access) and REFRESH.encode() not in bytes(refresh)
    cipher = TokenCipher(KEY)
    assert (cipher.decrypt(access), cipher.decrypt(refresh)) == (ACCESS, REFRESH)

    for secret in (ACCESS, REFRESH, SECRET, KEY):
        assert secret not in caplog.text


def test_connecting_starts_the_history_sync(client, queue):
    store_id = callback(client, start_connect(client)).json()["store_id"]
    assert queue.jobs == [(SYNC_HISTORY, store_id)]


def test_member_can_start_a_sync_again_and_see_it(client, queue):
    store_id = callback(client, start_connect(client)).json()["store_id"]
    response = client.post(f"/stores/{store_id}/sync")
    assert response.status_code == 202 and response.json() == {"queued": True}
    assert queue.jobs[-1] == (SYNC_HISTORY, store_id)
    assert client.get(f"/stores/{store_id}/sync").json() == []  # the worker has not run here


def test_a_store_you_are_not_a_member_of_is_not_found(client, queue):
    someone_elses = "00000000-0000-0000-0000-000000000001"
    assert client.post(f"/stores/{someone_elses}/sync").status_code == 404
    assert client.get(f"/stores/{someone_elses}/sync").status_code == 404
    assert queue.jobs == []


def test_state_works_only_once(client):
    state = start_connect(client)
    assert callback(client, state).status_code == 200
    replay = callback(client, state)
    assert replay.status_code == 400 and replay.json()["detail"] == "invalid_state"


def test_unknown_state_is_refused(client):
    assert callback(client, "never-issued").json()["detail"] == "invalid_state"


def test_callback_for_another_shop_than_requested_is_refused(client):
    state = start_connect(client, "aiaxon-dev")
    response = callback(client, state, shop="someone-else.myshopify.com")
    assert response.status_code == 400 and response.json()["detail"] == "invalid_state"


def test_callback_with_bad_hmac_is_refused(client):
    response = callback(client, start_connect(client), secret="wrong-secret")
    assert response.status_code == 400 and response.json()["detail"] == "invalid_callback"


def test_reconnecting_keeps_one_store(client):
    callback(client, start_connect(client))
    callback(client, start_connect(client))
    assert len(client.get("/stores").json()) == 1


# --- token renewal (expiring offline tokens) ---


@pytest.fixture
async def engine(test_db):
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield engine
    await engine.dispose()
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("TRUNCATE core.stores, core.accounts CASCADE")


async def connected_store(engine, test_db, expires_in: timedelta, refresh_in: timedelta):
    with psycopg.connect(test_db.admin) as conn:
        account = conn.execute(
            "INSERT INTO core.accounts (email) VALUES ('r@example.com') RETURNING id"
        ).fetchone()[0]
    now = datetime.now(UTC)
    grant = AccessGrant("shpat_old", "read_orders", now + expires_in, "shprt_old", now + refresh_in)
    return await save_connected_store(
        engine, TokenCipher(KEY), account, "shopify", "aiaxon-dev.myshopify.com", grant
    )


@pytest.mark.anyio
async def test_valid_token_is_used_as_is(engine, test_db):
    store_id = await connected_store(engine, test_db, timedelta(hours=1), timedelta(days=90))
    calls = []
    platform = ShopifyPlatform("id", SECRET, "", httpx2.MockTransport(lambda r: calls.append(r)))
    assert await access_token_for(store_id, engine, TokenCipher(KEY), platform) == "shpat_old"
    assert calls == []


@pytest.mark.anyio
async def test_expired_token_is_renewed_and_saved(engine, test_db):
    store_id = await connected_store(engine, test_db, timedelta(minutes=-1), timedelta(days=90))
    platform = ShopifyPlatform("id", SECRET, "", httpx2.MockTransport(token_endpoint))
    cipher = TokenCipher(KEY)
    assert await access_token_for(store_id, engine, cipher, platform) == ACCESS
    # The new pair was saved: the next call uses it without renewing again.
    no_calls = ShopifyPlatform("id", SECRET, "", httpx2.MockTransport(lambda r: 1 / 0))
    assert await access_token_for(store_id, engine, cipher, no_calls) == ACCESS


@pytest.mark.anyio
async def test_expired_refresh_token_means_reconnect(engine, test_db):
    store_id = await connected_store(engine, test_db, timedelta(minutes=-1), timedelta(minutes=-1))
    platform = ShopifyPlatform("id", SECRET, "", httpx2.MockTransport(token_endpoint))
    with pytest.raises(ReconnectNeeded):
        await access_token_for(store_id, engine, TokenCipher(KEY), platform)
