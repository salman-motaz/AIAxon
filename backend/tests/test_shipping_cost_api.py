"""What one delivery costs the owner (M-2.4): GET / PUT /stores/{store_id}/shipping-cost.

A dated setting with history, like purchase costs (M-1.4): the first value counts
"from the start", each change ends the current value and starts a new one.

Real database (aiaxon_test). Alice is a member of store A, Bob of store B
(`two_stores` in conftest.py). The clock is set by the test.
"""

from datetime import timedelta
from decimal import Decimal

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege

from tests.test_costs_api import NOW, clients  # noqa: F401  (a fixture used by name)
from tests.test_store_isolation import app_connection, ids


def url(store_id):
    return f"/stores/{store_id}/shipping-cost"


def rows(test_db):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT store_id, cost, valid_from, valid_to, entered_by FROM core.shipping_costs"
            " ORDER BY created_at, valid_from NULLS FIRST"
        ).fetchall()


def test_no_shipping_cost_yet(clients, two_stores):  # noqa: F811
    body = clients(two_stores.alice).get(url(two_stores.store_a)).json()
    assert body == {
        "currency": "ILS",
        "timezone": "Asia/Jerusalem",
        "cost": None,  # not entered: shipping is left out of the contribution margin
        "since": None,
        "history": [],
    }


def test_first_value_counts_from_the_start(clients, two_stores, test_db):  # noqa: F811
    response = clients(two_stores.alice).put(url(two_stores.store_a), json={"cost": "25.00"})
    assert response.status_code == 200
    body = response.json()  # the same answer as GET, with the new value
    assert (body["cost"], body["since"]) == ("25.00", None)
    (first,) = body["history"]
    assert (first["cost"], first["valid_from"], first["valid_to"]) == ("25.00", None, None)
    assert first["entered_at"].endswith("Z")
    assert rows(test_db) == [(two_stores.store_a, Decimal("25.0000"), None, None, two_stores.alice)]


def test_a_change_keeps_the_old_value_in_history(clients, two_stores, test_db):  # noqa: F811
    alice = clients(two_stores.alice)
    alice.put(url(two_stores.store_a), json={"cost": "25"})
    clients.clock["now"] = NOW + timedelta(days=3)
    body = alice.put(url(two_stores.store_a), json={"cost": "28,50"}).json()  # Excel's comma

    changed = (NOW + timedelta(days=3)).isoformat().replace("+00:00", "Z")
    assert (body["cost"], body["since"]) == ("28.50", changed)
    assert [(h["cost"], h["valid_from"], h["valid_to"]) for h in body["history"]] == [
        ("28.50", changed, None),  # newest first
        ("25.00", None, changed),
    ]
    assert [row[1:4] for row in rows(test_db)] == [  # cost, valid_from, valid_to
        (Decimal("25.0000"), None, NOW + timedelta(days=3)),
        (Decimal("28.5000"), NOW + timedelta(days=3), None),
    ]


def test_the_same_value_again_changes_nothing(clients, two_stores, test_db):  # noqa: F811
    alice = clients(two_stores.alice)
    alice.put(url(two_stores.store_a), json={"cost": "25"})
    clients.clock["now"] = NOW + timedelta(days=1)
    alice.put(url(two_stores.store_a), json={"cost": "25.00"})
    assert len(rows(test_db)) == 1


@pytest.mark.parametrize(
    ("typed", "code"),
    [("", "empty"), ("-5", "negative"), ("abc", "invalid"), ("1.234", "too_many_decimals")],
)
def test_a_bad_value_is_refused_with_a_code(clients, two_stores, test_db, typed, code):  # noqa: F811
    response = clients(two_stores.alice).put(url(two_stores.store_a), json={"cost": typed})
    assert response.status_code == 422
    assert response.json() == {"detail": {"errors": [{"code": code}]}}
    assert rows(test_db) == []


def test_a_json_number_is_refused(clients, two_stores):  # noqa: F811
    # Money is text: a JSON number could have been a float on the way.
    response = clients(two_stores.alice).put(url(two_stores.store_a), json={"cost": 25.5})
    assert response.status_code == 422


def test_non_member_gets_404(clients, two_stores, test_db):  # noqa: F811
    bob = clients(two_stores.bob)
    assert bob.get(url(two_stores.store_a)).json() == {"detail": "store_not_found"}
    response = bob.put(url(two_stores.store_a), json={"cost": "1"})
    assert response.status_code == 404
    assert rows(test_db) == []


def test_each_store_has_its_own_value(clients, two_stores):  # noqa: F811
    clients(two_stores.alice).put(url(two_stores.store_a), json={"cost": "25"})
    clients(two_stores.bob).put(url(two_stores.store_b), json={"cost": "40"})
    assert clients(two_stores.alice).get(url(two_stores.store_a)).json()["cost"] == "25.00"
    body = clients(two_stores.bob).get(url(two_stores.store_b)).json()
    assert (body["cost"], len(body["history"])) == ("40.00", 1)


def test_store_a_cannot_read_or_write_store_b_shipping_cost(test_db, two_stores):
    """Row-Level Security on core.shipping_costs, as the API's own database role."""
    with psycopg.connect(test_db.admin) as conn:
        for store in (two_stores.store_a, two_stores.store_b):
            conn.execute(
                "INSERT INTO core.shipping_costs (store_id, cost) VALUES (%s, 20)", (store,)
            )
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT store_id FROM core.shipping_costs") == {two_stores.store_a}
        changed = conn.execute(
            "UPDATE core.shipping_costs SET cost = 0 WHERE store_id = %s", (two_stores.store_b,)
        )
        assert changed.rowcount == 0
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.shipping_costs (store_id, cost) VALUES (%s, 1)",
                (two_stores.store_b,),
            )
        conn.rollback()
