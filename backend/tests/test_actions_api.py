"""The actions API (M-3.5, M-3.6): approve carries a decision out, the log, undo, "I did it".

Real database (aiaxon_test); the client is Alice, member of store A (Shopify, not in
EXECUTOR_STORES) and of a demo store D (FAKE platform: our own rows).

Hand numbers (phase-3.md, Task 3.6): a discount at 117.00 -> 84.00 with compare_at
117.00; undo -> 117.00 / empty.
"""

from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.actions.writers import get_writer_for
from app.config import get_settings
from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.platforms.demo import DemoPlatform
from tests.test_actions_executor import DISCOUNT, add_decision, add_product, prices
from tests.test_actions_executor import stores as stores  # noqa: F401  (fixture)


@pytest.fixture
def client(test_db, stores, log_in):
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    with TestClient(app) as test_client:
        log_in(test_client, stores.alice)
        yield test_client
    app.dependency_overrides.clear()


def approve(client, store, decision):
    return client.post(f"/stores/{store}/decisions/{decision}/approve")


def actions(client, store):
    return client.get(f"/stores/{store}/actions")


def post(client, store, action_id, what):
    return client.post(f"/stores/{store}/actions/{action_id}/{what}")


def log_count(test_db, action_id=None):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT count(*) FROM core.action_log WHERE CAST(%s AS uuid) IS NULL OR action_id = %s",
            (action_id, action_id),
        ).fetchone()[0]


def demo_discount(test_db, stores):
    product, variants = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])
    decision = add_decision(
        test_db, stores.demo, "dead_stock", "discount", product, DISCOUNT, status="pending"
    )
    return decision, variants


def action_for_decision(test_db, store, decision, status, kind="discount", decision_status=None):
    """An action row linked to a decision in any state (to test the routes' own guard)."""
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.actions (store_id, decision_id, kind, status, before, after,"
            " planned) VALUES (%s, %s, %s, %s, '{\"variants\": []}', '{\"variants\": []}',"
            ' \'{"product_platform_id": "p"}\') RETURNING id',
            (store, decision, kind, status),
        ).fetchone()[0]


# --- approve carries it out ---


def test_approve_a_discount_on_the_demo_store_changes_the_price(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)

    response = approve(client, stores.demo, decision)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "approved"
    action = body["action"]
    assert (action["kind"], action["status"], action["error"]) == ("discount", "done", None)
    assert action["summary"]["price_before"] == "117.00"
    assert action["summary"]["price_after"] == "84.00"
    assert action["summary"]["compare_at_after"] == "117.00"
    assert prices(test_db, variants) == [(Decimal("84.00"), Decimal("117.00"))]


def test_a_second_approve_is_refused_and_runs_nothing_again(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)
    first = approve(client, stores.demo, decision).json()["action"]
    logged = log_count(test_db, first["id"])

    second = approve(client, stores.demo, decision)

    assert second.status_code == 409
    assert second.json()["detail"] == "decision_already_decided"
    assert log_count(test_db, first["id"]) == logged
    assert prices(test_db, variants) == [(Decimal("84.00"), Decimal("117.00"))]


def test_reject_changes_nothing_in_the_store(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)
    assert client.post(f"/stores/{stores.demo}/decisions/{decision}/reject").status_code == 200
    assert prices(test_db, variants) == [(Decimal("117.00"), None)]
    assert actions(client, stores.demo).json() == []


def test_approve_on_a_shopify_store_not_allowed_records_approval_and_a_failed_action(
    client, test_db, stores
):
    product, variants = add_product(test_db, stores.store_a, "מטריה", [("v-1", "117.00", None)])
    decision = add_decision(
        test_db, stores.store_a, "dead_stock", "discount", product, DISCOUNT, status="pending"
    )
    called = []
    app.dependency_overrides[get_writer_for] = lambda: lambda s, e: called.append(s)

    body = approve(client, stores.store_a, decision).json()

    assert body["status"] == "approved"
    assert (body["action"]["status"], body["action"]["error"]) == ("failed", "executor_disabled")
    assert called == []  # no writer was even made
    assert prices(test_db, variants) == [(Decimal("117.00"), None)]


def test_approve_on_an_allowed_shopify_store_uses_the_writer(client, test_db, stores):
    """EXECUTOR_STORES lists store A: the executor runs (here with the demo writer as fake)."""
    product, variants = add_product(test_db, stores.store_a, "מטריה", [("v-1", "117.00", None)])
    decision = add_decision(
        test_db, stores.store_a, "dead_stock", "discount", product, DISCOUNT, status="pending"
    )
    allowed = get_settings().model_copy(update={"executor_stores": "store-a.myshopify.com"})
    app.dependency_overrides[get_settings] = lambda: allowed
    app.dependency_overrides[get_writer_for] = lambda: lambda s, e: DemoPlatform().writer(s.id, e)

    body = approve(client, stores.store_a, decision).json()

    assert body["action"]["status"] == "done"
    assert prices(test_db, variants) == [(Decimal("84.00"), Decimal("117.00"))]


def test_approve_reorder_asks_the_owner_and_i_did_it(client, test_db, stores):
    decision = add_decision(test_db, stores.demo, "reorder", None, status="pending")

    action = approve(client, stores.demo, decision).json()["action"]
    assert (action["kind"], action["status"]) == ("ask_owner", "waiting_owner")

    done = post(client, stores.demo, action["id"], "done")
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "owner_done"
    with psycopg.connect(test_db.admin) as conn:
        done_by, done_at = conn.execute(
            "SELECT done_by, done_at FROM core.actions WHERE id = %s", (action["id"],)
        ).fetchone()
    assert done_by == stores.alice and done_at is not None

    again = post(client, stores.demo, action["id"], "done")
    assert (again.status_code, again.json()["detail"]) == (409, "action_not_waiting")
    no_undo = post(client, stores.demo, action["id"], "undo")
    assert (no_undo.status_code, no_undo.json()["detail"]) == (409, "action_not_undoable")


@pytest.mark.parametrize("type_", ["profit", "promote"])
def test_profit_and_promote_also_ask_the_owner(client, test_db, stores, type_):
    product = add_product(test_db, stores.demo, "מטריה", [("dv-1", "117.00", None)])[0]
    reason = "loss" if type_ == "profit" else "promote"
    decision = add_decision(test_db, stores.demo, type_, reason, product, status="pending")
    action = approve(client, stores.demo, decision).json()["action"]
    assert (action["kind"], action["status"]) == ("ask_owner", "waiting_owner")


def test_done_on_a_price_action_is_refused(client, test_db, stores):
    decision, _ = demo_discount(test_db, stores)
    action = approve(client, stores.demo, decision).json()["action"]
    response = post(client, stores.demo, action["id"], "done")
    assert (response.status_code, response.json()["detail"]) == (409, "action_not_waiting")


# --- undo ---


def test_undo_through_the_api_and_not_twice(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)
    action = approve(client, stores.demo, decision).json()["action"]

    response = post(client, stores.demo, action["id"], "undo")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "undone"
    assert prices(test_db, variants) == [(Decimal("117.00"), None)]
    again = post(client, stores.demo, action["id"], "undo")
    assert (again.status_code, again.json()["detail"]) == (409, "action_not_done")


def test_undo_after_the_price_changed_is_refused(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)
    action = approve(client, stores.demo, decision).json()["action"]
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.variants SET price = 90 WHERE id = %s", (variants[0],))

    response = post(client, stores.demo, action["id"], "undo")

    assert (response.status_code, response.json()["detail"]) == (409, "changed_since")
    assert prices(test_db, variants) == [(Decimal("90.00"), Decimal("117.00"))]


# --- no route acts on a decision that is not approved ---


@pytest.mark.parametrize("decision_status", ["pending", "rejected"])
@pytest.mark.parametrize(
    "what, kind, status",
    [
        ("undo", "discount", "done"),
        ("done", "ask_owner", "waiting_owner"),
        ("reconcile", "discount", "needs_check"),
    ],
)
def test_action_routes_refuse_a_decision_that_is_not_approved(
    client, test_db, stores, decision_status, what, kind, status
):
    decision = add_decision(test_db, stores.demo, "reorder", None, status=decision_status)
    action = action_for_decision(test_db, stores.demo, decision, status, kind)
    logged = log_count(test_db)

    response = post(client, stores.demo, action, what)

    assert (response.status_code, response.json()["detail"]) == (409, "decision_not_approved")
    assert log_count(test_db) == logged
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute(
            "SELECT status FROM core.actions WHERE id = %s", (action,)
        ).fetchone() == (status,)


# --- the log ---


def test_the_log_newest_first_with_decision_product_and_steps(client, test_db, stores):
    first, _ = demo_discount(test_db, stores)
    approve(client, stores.demo, first)
    reorder = add_decision(test_db, stores.demo, "reorder", None, status="pending")
    approve(client, stores.demo, reorder)

    body = actions(client, stores.demo).json()

    assert [a["kind"] for a in body] == ["ask_owner", "discount"]
    discount = body[1]
    assert (discount["decision_type"], discount["decision_reason"]) == ("dead_stock", "discount")
    assert discount["product_title"] == "מטריה"
    assert [e["event"] for e in discount["events"]] == [
        "created",
        "snapshot",
        "write",
        "read_back",
        "done",
    ]
    assert discount["events"][2]["details"] == {
        "platform_id": "dv-1",
        "price": "84.00",
        "compare_at_price": "117.00",
    }


def test_the_decisions_list_shows_the_action(client, test_db, stores):
    decision, _ = demo_discount(test_db, stores)
    action = approve(client, stores.demo, decision).json()["action"]

    listed = client.get(f"/stores/{stores.demo}/decisions").json()

    assert listed[0]["action"] == {
        "id": action["id"],
        "kind": "discount",
        "status": "done",
        "error": None,
    }


def test_other_stores_actions_are_not_found(client, test_db, stores):
    decision = add_decision(test_db, stores.store_b, "reorder", None)
    action_b = action_for_decision(test_db, stores.store_b, decision, "waiting_owner", "ask_owner")

    through_mine = post(client, stores.demo, action_b, "done")
    assert (through_mine.status_code, through_mine.json()["detail"]) == (404, "action_not_found")
    for response in (
        actions(client, stores.store_b),
        post(client, stores.store_b, action_b, "done"),
        post(client, stores.store_b, action_b, "undo"),
    ):
        assert (response.status_code, response.json()["detail"]) == (404, "store_not_found")
    assert actions(client, stores.demo).json() == []


def test_unknown_action_is_not_found(client, stores):
    response = post(client, stores.demo, uuid4(), "undo")
    assert (response.status_code, response.json()["detail"]) == (404, "action_not_found")


# --- the demo platform can't be connected ---


def test_a_demo_store_cannot_be_connected(client):
    response = client.get("/stores/connect/demo", params={"store": "anything"})
    assert (response.status_code, response.json()["detail"]) == (
        404,
        "unknown_or_unconfigured_platform",
    )
    assert client.post("/webhooks/demo", content=b"{}").status_code == 404


# --- reconcile (fix round 1) ---


def test_reconcile_through_the_api_settles_a_needs_check(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)
    action = approve(client, stores.demo, decision).json()["action"]
    with psycopg.connect(test_db.admin) as conn:  # as if the read back had failed
        conn.execute(
            "UPDATE core.actions SET status = 'needs_check', error = 'unclear_write' WHERE id = %s",
            (action["id"],),
        )
    listed = client.get(f"/stores/{stores.demo}/decisions").json()[0]["action"]
    assert (listed["status"], listed["error"]) == ("needs_check", "unclear_write")

    response = post(client, stores.demo, action["id"], "reconcile")

    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["error"]) == ("done", None)
    assert prices(test_db, variants) == [(Decimal("84.00"), Decimal("117.00"))]
    again = post(client, stores.demo, action["id"], "reconcile")
    assert (again.status_code, again.json()["detail"]) == (409, "action_not_needs_check")
