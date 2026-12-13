"""Decisions (F-0.7): the owner sees decisions and approves or rejects them.

Real database (aiaxon_test). The fake login (app/auth.py) is set to Alice's
email, so every API call here is made by Alice, a member of store A only.
"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings
from app.db import get_engine, sqlalchemy_url
from app.main import app
from tests.test_store_isolation import app_connection

# An ordered list, in reading order (a JSON object would not keep its key order).
PROFIT_NUMBERS = [
    {"name": "price_with_vat", "value": "117.00", "unit": "ILS"},
    {"name": "price_without_vat", "value": "99.15", "unit": "ILS"},
    {"name": "cost", "value": "85.00", "unit": "ILS"},
    {"name": "profit_per_unit", "value": "14.15", "unit": "ILS"},
]


@pytest.fixture
def client(test_db, two_stores):
    """API client logged in (fake login) as Alice, member of store A."""
    settings = get_settings().model_copy(
        update={"app_env": "test", "dev_account_email": "alice@example.com"}
    )
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def add_decision(
    test_db,
    store_id,
    type_="profit",
    numbers=None,
    confidence="high",
    status="pending",
    minutes_ago=0,
):
    """Insert a decision as the owner (no store session needed). Returns its id."""
    created_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    decided_at = None if status == "pending" else created_at
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.decisions"
            " (store_id, type, numbers, confidence, status, created_at, decided_at)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                store_id,
                type_,
                json.dumps(numbers or []),
                confidence,
                status,
                created_at,
                decided_at,
            ),
        ).fetchone()[0]


def saved(test_db, decision_id):
    """The decision as stored in the database, read with the owner connection."""
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT status, decided_at, decided_by FROM core.decisions WHERE id = %s",
            (decision_id,),
        ).fetchone()


def url(store_id, decision_id=None, action=None):
    path = f"/stores/{store_id}/decisions"
    if decision_id:
        path += f"/{decision_id}/{action}"
    return path


# --- list ---


def test_list_returns_only_this_stores_decisions_newest_first(client, test_db, two_stores):
    old = add_decision(test_db, two_stores.store_a, "reorder", minutes_ago=10)
    new = add_decision(test_db, two_stores.store_a, "profit", minutes_ago=1)
    add_decision(test_db, two_stores.store_b, "dead_stock")

    response = client.get(url(two_stores.store_a))

    assert response.status_code == 200, response.text
    body = response.json()
    assert [d["id"] for d in body] == [str(new), str(old)]
    assert set(body[0]) == {
        "id",
        "type",
        "numbers",
        "explanation",
        "confidence",
        "status",
        "created_at",
        "decided_at",
    }


def test_list_status_filter(client, test_db, two_stores):
    pending = add_decision(test_db, two_stores.store_a, status="pending")
    approved = add_decision(test_db, two_stores.store_a, status="approved")
    rejected = add_decision(test_db, two_stores.store_a, status="rejected")

    for status, expected in [("pending", pending), ("approved", approved), ("rejected", rejected)]:
        body = client.get(url(two_stores.store_a), params={"status": status}).json()
        assert [d["id"] for d in body] == [str(expected)]


def test_list_unknown_status_is_refused(client, two_stores):
    assert client.get(url(two_stores.store_a), params={"status": "maybe"}).status_code == 422


def test_numbers_keep_exact_decimal_strings(client, test_db, two_stores):
    add_decision(test_db, two_stores.store_a, numbers=PROFIT_NUMBERS)
    body = client.get(url(two_stores.store_a)).json()
    assert body[0]["numbers"] == PROFIT_NUMBERS
    assert body[0]["numbers"][3] == {"name": "profit_per_unit", "value": "14.15", "unit": "ILS"}


def test_numbers_keep_their_order(client, test_db, two_stores):
    """Names chosen so that alphabetical or jsonb key order would differ from reading order."""
    numbers = [
        {"name": name, "value": "1", "unit": "units"} for name in ["zeta", "alpha", "mid", "beta"]
    ]
    add_decision(test_db, two_stores.store_a, numbers=numbers)
    body = client.get(url(two_stores.store_a)).json()
    assert [n["name"] for n in body[0]["numbers"]] == ["zeta", "alpha", "mid", "beta"]


# --- approve / reject ---


def test_approve_pending_decision(client, test_db, two_stores):
    decision = add_decision(test_db, two_stores.store_a, numbers=PROFIT_NUMBERS)

    response = client.post(url(two_stores.store_a, decision, "approve"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(decision)
    assert body["status"] == "approved"
    assert body["decided_at"] is not None
    assert body["numbers"] == PROFIT_NUMBERS
    status, decided_at, decided_by = saved(test_db, decision)
    assert (status, decided_by) == ("approved", two_stores.alice)
    assert decided_at is not None


def test_reject_pending_decision(client, test_db, two_stores):
    decision = add_decision(test_db, two_stores.store_a)

    response = client.post(url(two_stores.store_a, decision, "reject"))

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"
    status, decided_at, decided_by = saved(test_db, decision)
    assert (status, decided_by) == ("rejected", two_stores.alice)
    assert decided_at is not None


@pytest.mark.parametrize("first", ["approve", "reject"])
@pytest.mark.parametrize("second", ["approve", "reject"])
def test_deciding_twice_is_refused_and_changes_nothing(client, test_db, two_stores, first, second):
    decision = add_decision(test_db, two_stores.store_a)
    assert client.post(url(two_stores.store_a, decision, first)).status_code == 200
    before = saved(test_db, decision)

    response = client.post(url(two_stores.store_a, decision, second))

    assert response.status_code == 409
    assert response.json()["detail"] == "decision_already_decided"
    assert saved(test_db, decision) == before


def test_unknown_decision_is_not_found(client, two_stores):
    response = client.post(url(two_stores.store_a, uuid4(), "approve"))
    assert response.status_code == 404
    assert response.json()["detail"] == "decision_not_found"


@pytest.mark.parametrize("action", ["approve", "reject"])
def test_other_stores_decision_through_my_store_is_not_found(client, test_db, two_stores, action):
    """Store B's decision id, sent through store A's URL (where Alice is a member)."""
    decision_b = add_decision(test_db, two_stores.store_b)

    response = client.post(url(two_stores.store_a, decision_b, action))

    assert response.status_code == 404
    assert response.json()["detail"] == "decision_not_found"
    assert saved(test_db, decision_b) == ("pending", None, None)


def test_store_i_am_not_a_member_of_is_not_found(client, test_db, two_stores):
    """Alice is not a member of store B: she can neither list nor decide there."""
    decision_b = add_decision(test_db, two_stores.store_b)

    listing = client.get(url(two_stores.store_b))
    approve = client.post(url(two_stores.store_b, decision_b, "approve"))
    reject = client.post(url(two_stores.store_b, decision_b, "reject"))

    for response in (listing, approve, reject):
        assert response.status_code == 404
        assert response.json()["detail"] == "store_not_found"
    assert saved(test_db, decision_b) == ("pending", None, None)


# --- Row-Level Security, as the API's database role ---


def test_rls_store_a_cannot_see_or_change_store_b_decisions(test_db, two_stores):
    mine = add_decision(test_db, two_stores.store_a)
    theirs = add_decision(test_db, two_stores.store_b)
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        visible = {row[0] for row in conn.execute("SELECT id FROM core.decisions").fetchall()}
        assert visible == {mine}
        updated = conn.execute(
            "UPDATE core.decisions SET status = 'approved', decided_at = now() WHERE id = %s",
            (theirs,),
        )
        deleted = conn.execute("DELETE FROM core.decisions WHERE id = %s", (theirs,))
        assert (updated.rowcount, deleted.rowcount) == (0, 0)
        conn.commit()
    assert saved(test_db, theirs) == ("pending", None, None)


def test_rls_store_a_cannot_insert_decisions_for_store_b(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.decisions (store_id, type, confidence)"
                " VALUES (%s, 'profit', 'high')",
                (two_stores.store_b,),
            )
        conn.rollback()


def test_rls_no_store_set_means_no_decisions(test_db, two_stores):
    add_decision(test_db, two_stores.store_a)
    with app_connection(test_db) as conn:
        assert conn.execute("SELECT id FROM core.decisions").fetchall() == []


# --- database constraints ---


@pytest.mark.parametrize(
    "columns, values",
    [
        ("type, confidence", "'discount_everything', 'high'"),
        ("type, confidence", "'profit', 'certain'"),
        ("type, confidence, status", "'profit', 'high', 'maybe'"),
        # pending, but with a decision time
        ("type, confidence, status, decided_at", "'profit', 'high', 'pending', now()"),
        # approved, but without a decision time
        ("type, confidence, status", "'profit', 'high', 'approved'"),
    ],
)
def test_database_refuses_invalid_decisions(test_db, two_stores, columns, values):
    """Each case breaks one rule; the database itself refuses it."""
    with psycopg.connect(test_db.admin) as conn:
        with pytest.raises(CheckViolation):
            conn.execute(
                f"INSERT INTO core.decisions (store_id, {columns}) VALUES (%s, {values})",
                (two_stores.store_a,),
            )


@pytest.mark.parametrize(
    "numbers",
    [
        # Money is never a float: a JSON number instead of a decimal string.
        [{"name": "profit_per_unit", "value": 14.15, "unit": "ILS"}],
        # Not a list (an object, like the old shape).
        {"profit_per_unit": {"value": "14.15", "unit": "ILS"}},
        # A missing field.
        [{"name": "cost", "value": "85.00"}],
        [{"value": "85.00", "unit": "ILS"}],
        [{"name": "cost", "unit": "ILS"}],
        # An unknown unit.
        [{"name": "cost", "value": "85.00", "unit": "USD"}],
        # One good element does not hide a bad one.
        [
            {"name": "cost", "value": "85.00", "unit": "ILS"},
            {"name": "units", "value": 3, "unit": "units"},
        ],
        # Not an object at all.
        ["85.00"],
        # A list inside the list (would slip past a lax JSONPath check).
        [[{"name": "cost", "value": "85.00", "unit": "ILS"}]],
        [
            [
                {"name": "cost", "value": 85, "unit": "ILS"},
                {"name": "other", "value": "x", "unit": "ILS"},
            ]
        ],
        # A unit that is a list, not a string.
        [{"name": "cost", "value": "85.00", "unit": ["ILS"]}],
        # A value that is a string but not a decimal number.
        [{"name": "cost", "value": "abc", "unit": "ILS"}],
        [{"name": "cost", "value": "14,15", "unit": "ILS"}],
        # The same name twice in one decision.
        [
            {"name": "cost", "value": "85.00", "unit": "ILS"},
            {"name": "cost", "value": "86.00", "unit": "ILS"},
        ],
        # A name that is not lowercase letters and underscores.
        [{"name": "Bad.Name", "value": "85.00", "unit": "ILS"}],
    ],
)
def test_database_refuses_invalid_numbers(test_db, two_stores, numbers):
    with psycopg.connect(test_db.admin) as conn:
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO core.decisions (store_id, type, confidence, numbers)"
                " VALUES (%s, 'profit', 'high', %s)",
                (two_stores.store_a, json.dumps(numbers)),
            )


def test_database_accepts_valid_numbers_and_empty_list(test_db, two_stores):
    add_decision(test_db, two_stores.store_a, numbers=PROFIT_NUMBERS)
    add_decision(test_db, two_stores.store_a, numbers=[])
    add_decision(
        test_db,
        two_stores.store_a,
        numbers=[
            {"name": "change", "value": "-3", "unit": "percent"},
            {"name": "order_quantity", "value": "66", "unit": "units"},
        ],
    )
