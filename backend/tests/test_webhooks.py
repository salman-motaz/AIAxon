"""Webhooks (S-1.4): signature check, saving once, handling each topic, and the
hourly catch-up that covers a lost webhook. Fake Shopify, real test database."""

import base64
import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_engine, sqlalchemy_url
from app.jobs import CATCH_UP, HANDLE_WEBHOOK, get_job_queue
from app.main import app
from app.platforms import get_platforms
from app.platforms.base import InvalidWebhook
from app.platforms.shopify_data import WEBHOOK_TOPICS
from app.sync.runs import catch_up
from app.sync.webhooks import handle_webhook_event
from app.worker import catch_up_all_stores
from tests import shopify_fixtures as fx

SHOP = "aiaxon-dev.myshopify.com"

pytestmark = pytest.mark.anyio  # every test here is async (fake_store is an async fixture)


def signed(payload: dict, topic: str, event_id: str = "evt-1", secret: str = fx.CLIENT_SECRET):
    body = json.dumps(payload).encode()
    signature = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest())
    headers = {
        "X-Shopify-Hmac-Sha256": signature.decode(),
        "X-Shopify-Shop-Domain": SHOP,
        "X-Shopify-Topic": topic,
        "X-Shopify-Event-Id": event_id,
        "X-Shopify-Webhook-Id": "delivery-xyz",
        "Content-Type": "application/json",
    }
    return body, headers


def query(test_db, sql, *params):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(sql, params).fetchall()


# ---- the signature -------------------------------------------------------------


async def test_a_correctly_signed_webhook_is_accepted(fake_store):
    body, headers = signed({"id": 1}, "orders/create")
    event = fake_store.platform.verify_webhook(body, headers)
    assert (event.platform_store_id, event.topic, event.delivery_key) == (
        SHOP,
        "orders/create",
        "evt-1",
    )


async def test_a_changed_body_or_wrong_secret_is_refused(fake_store):
    body, headers = signed({"id": 1}, "orders/create")
    with pytest.raises(InvalidWebhook):
        fake_store.platform.verify_webhook(body.replace(b"1", b"2"), headers)
    body, headers = signed({"id": 1}, "orders/create", secret="someone-else")
    with pytest.raises(InvalidWebhook):
        fake_store.platform.verify_webhook(body, headers)


async def test_each_topic_becomes_a_change(fake_store):
    platform = fake_store.platform
    from app.platforms.base import WebhookEvent

    def change(topic, payload):
        return platform.webhook_change(WebhookEvent(SHOP, topic, "k", payload))

    order = {"id": 1001, "admin_graphql_api_id": "gid://shopify/Order/1001"}
    assert change("orders/updated", order).platform_id == "gid://shopify/Order/1001"
    assert change("products/delete", {"id": 2}).platform_id == "gid://shopify/Product/2"
    stock = change("inventory_levels/update", {"inventory_item_id": 10, "available": 3})
    assert (stock.kind, stock.platform_id) == ("stock", "gid://shopify/InventoryItem/10")
    assert change("app/uninstalled", {"id": 1}).kind == "uninstalled"
    assert change("shop/update", {}) is None


# ---- receiving: POST /webhooks/shopify -------------------------------------------


class FakeQueue:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, function, *args, **kwargs):
        self.jobs.append((function, *args))


@pytest.fixture
def client(fake_store, test_db):
    queue = FakeQueue()
    app.dependency_overrides[get_platforms] = lambda: {"shopify": fake_store.platform}
    app.dependency_overrides[get_job_queue] = lambda: queue
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    with TestClient(app) as test_client:
        test_client.queue = queue
        yield test_client
    app.dependency_overrides.clear()


def post(client, payload, topic="orders/create", **kwargs):
    body, headers = signed(payload, topic, **kwargs)
    return client.post("/webhooks/shopify", content=body, headers=headers)


async def test_webhook_is_saved_then_queued(client, fake_store, test_db):
    response = post(client, {"id": 1004, "admin_graphql_api_id": "gid://shopify/Order/1004"})
    assert response.status_code == 200
    ((topic, payload, processed),) = query(
        test_db, "SELECT topic, payload, processed_at FROM raw.webhook_events"
    )
    assert topic == "orders/create" and payload["id"] == 1004 and processed is None
    (event_id,) = query(test_db, "SELECT id FROM raw.webhook_events")[0]
    assert client.queue.jobs == [(HANDLE_WEBHOOK, str(fake_store.store_id), str(event_id))]


async def test_a_retried_delivery_is_saved_and_handled_once(client, test_db):
    for _ in range(3):  # Shopify retries when it did not get our 200 in time
        assert post(client, {"id": 1004}, event_id="same-event").status_code == 200
    assert query(test_db, "SELECT count(*) FROM raw.webhook_events") == [(1,)]
    assert len(client.queue.jobs) == 1


async def test_a_forged_webhook_is_refused_and_not_saved(client, test_db):
    response = post(client, {"id": 1004}, secret="attacker")
    assert response.status_code == 401 and response.json()["detail"] == "invalid_webhook"
    assert query(test_db, "SELECT count(*) FROM raw.webhook_events") == [(0,)]
    assert client.queue.jobs == []


async def test_a_webhook_for_an_unknown_store_is_answered_but_ignored(client, test_db):
    body, headers = signed({"id": 1}, "orders/create")
    headers["X-Shopify-Shop-Domain"] = "someone-else.myshopify.com"
    response = client.post("/webhooks/shopify", content=body, headers=headers)
    assert response.status_code == 200 and response.json()["ignored"] == "unknown_store"
    assert client.queue.jobs == []


# ---- handling a saved event (the worker) ------------------------------------------


async def save_event(fake_store, test_db, topic, payload, key="evt"):
    rows = query(
        test_db,
        "INSERT INTO raw.webhook_events (store_id, topic, delivery_key, payload)"
        " VALUES (%s, %s, %s, %s) RETURNING id",
        fake_store.store_id,
        topic,
        key,
        json.dumps(payload),
    )
    return rows[0][0]


async def handle(fake_store, event_id, now=None):
    s = fake_store
    return await handle_webhook_event(s.store_id, event_id, s.engine, s.cipher, s.platform, now)


async def test_a_new_order_appears_after_its_webhook(fake_store, test_db):
    await fake_store.run()
    fake_store.shopify.orders.append(
        fx.order(1004, "2026-12-13T11:58:00Z", [fx.line(4, 20, "39.9", 1, "6.09")], "39.9", "6.09")
    )
    event = await save_event(
        fake_store,
        test_db,
        "orders/create",
        {"id": 1004, "admin_graphql_api_id": "gid://shopify/Order/1004"},
    )

    assert await handle(fake_store, event) == "order #1004 saved"
    assert query(test_db, "SELECT total_price FROM core.orders WHERE name = '#1004'") != []
    assert query(test_db, "SELECT processed_at IS NOT NULL, error FROM raw.webhook_events") == [
        (True, None)
    ]
    assert await handle(fake_store, event) == "nothing to do"  # handled once only


async def test_a_stock_change_updates_stock_and_todays_snapshot(fake_store, test_db):
    await fake_store.run()
    fake_store.shopify.variants[0] = fx.variant(10, 1, stock={fx.LOCATION["id"]: 4})  # sold
    event = await save_event(
        fake_store, test_db, "inventory_levels/update", {"inventory_item_id": 10, "available": 4}
    )
    later = fake_store.now + timedelta(hours=2)

    assert await handle(fake_store, event, now=later) == "stock saved"
    assert query(
        test_db,
        """
        SELECT s.available, n.day::text, n.available FROM core.stock_levels s
        JOIN core.variants v ON v.id = s.variant_id
        JOIN core.stock_snapshots n ON n.variant_id = v.id
        WHERE v.platform_id = 'gid://shopify/ProductVariant/10'""",
    ) == [(4, "2026-12-13", 4)]


async def test_a_deleted_product_is_marked_not_erased(fake_store, test_db):
    await fake_store.run()
    fake_store.shopify.products.pop(0)  # product 1 deleted in the store
    event = await save_event(fake_store, test_db, "products/delete", {"id": 1})
    assert await handle(fake_store, event) == "product marked deleted"
    assert query(
        test_db, "SELECT title, deleted_at IS NOT NULL FROM core.products ORDER BY title"
    ) == [("חולצת קיץ", False), ("מטריה", True)]


async def test_uninstalling_the_app_stops_the_hourly_sync(fake_store, test_db):
    await fake_store.run()
    event = await save_event(fake_store, test_db, "app/uninstalled", {"id": 1})
    assert await handle(fake_store, event) == "store disconnected"
    with psycopg.connect(test_db.app) as conn:  # the app role, through the narrow function
        assert conn.execute("SELECT core.connected_store_ids()").fetchall() == []


async def test_a_failed_event_keeps_its_error_for_later(fake_store, test_db):
    await fake_store.run()
    fake_store.shopify.orders.append(
        fx.order(1004, "2026-12-13T11:58:00Z", [fx.line(4, 20, "39.9", 1, "6.09")], "39.9", "6.09")
    )
    fake_store.shopify.orders[-1]["lineItems"]["pageInfo"]["hasNextPage"] = True
    event = await save_event(
        fake_store,
        test_db,
        "orders/create",
        {"id": 1004, "admin_graphql_api_id": "gid://shopify/Order/1004"},
    )
    with pytest.raises(Exception, match="lines of order #1004"):
        await handle(fake_store, event)
    ((processed, error),) = query(test_db, "SELECT processed_at, error FROM raw.webhook_events")
    assert processed is None and error.startswith("PlatformDataError")


# ---- the hourly catch-up: nothing lost if a webhook fails --------------------------


async def run_catch_up(fake_store, now, webhook_url=None):
    s = fake_store
    return await catch_up(s.store_id, s.engine, s.cipher, s.platform, now, webhook_url)


async def test_an_order_whose_webhook_never_arrived_is_found_within_the_hour(fake_store, test_db):
    await fake_store.run()  # history at 12:00
    # 12:40: a sale happens, but its webhook is lost (our server was down).
    fake_store.shopify.orders.append(
        fx.order(
            1004,
            "2026-12-13T12:40:00Z",
            [fx.line(4, 20, "39.9", 1, "6.09")],
            "39.9",
            "6.09",
            updated_at="2026-12-13T12:40:00Z",
        )
    )
    counts = await run_catch_up(fake_store, fake_store.now + timedelta(hours=1))

    assert counts["orders"] == 1  # only what changed since the last sync, not all 3 again
    assert query(test_db, "SELECT count(*) FROM core.orders WHERE name = '#1004'") == [(1,)]
    assert query(test_db, "SELECT kind, status FROM core.sync_runs ORDER BY started_at") == [
        ("history", "done"),
        ("catchup", "done"),
    ]
    searches = [
        r["variables"]["search"]
        for r in fake_store.shopify.requests
        if r["variables"].get("sort") == "UPDATED_AT"
    ]
    assert searches == ["updated_at:>='2026-12-13T11:45:00Z'"]  # last start − 15 minutes


async def test_catch_up_without_a_first_sync_does_the_full_history(fake_store, test_db):
    counts = await run_catch_up(fake_store, fake_store.now)
    assert counts["orders"] == 3
    assert query(test_db, "SELECT kind FROM core.sync_runs") == [("history",)]


async def test_the_snapshot_day_is_the_stores_own_day(fake_store, test_db):
    # 23:30 UTC on 13 Dec is already 01:30 on 14 Dec in Jerusalem.
    await fake_store.run(now=datetime(2026, 12, 13, 23, 30, tzinfo=UTC))
    assert query(test_db, "SELECT DISTINCT day::text FROM core.stock_snapshots") == [
        ("2026-12-14",)
    ]


async def test_webhooks_are_registered_once_with_ids_only(fake_store):
    url = "https://example.ngrok-free.dev/webhooks/shopify"
    counts = await fake_store.run(webhook_url=url)
    assert counts["webhooks_added"] == len(WEBHOOK_TOPICS)
    subs = fake_store.shopify.webhooks
    assert {s["topic"] for s in subs} == set(WEBHOOK_TOPICS) and {s["uri"] for s in subs} == {url}
    for sub in subs:  # no customer fields: only ids, dates and stock numbers
        assert set(sub["includeFields"]) <= {
            "id",
            "admin_graphql_api_id",
            "updated_at",
            "inventory_item_id",
            "location_id",
            "available",
        }
    counts = await run_catch_up(fake_store, fake_store.now + timedelta(hours=1), url)
    assert counts["webhooks_added"] == 0


class FakeRedis:
    def __init__(self):
        self.jobs = []

    async def enqueue_job(self, function, *args, **kwargs):
        self.jobs.append((function, *args, kwargs.get("_job_id")))


async def test_the_hourly_job_queues_one_catch_up_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await catch_up_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(CATCH_UP, store, f"{CATCH_UP}:{store}")]
