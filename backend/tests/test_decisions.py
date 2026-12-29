"""Decisions (F-0.7): the owner sees decisions and approves or rejects them.

Real database (aiaxon_test). The client is logged in as Alice (a real session,
see `log_in` in conftest.py), so every API call here is made by Alice, a member
of store A only.
"""

import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, InsufficientPrivilege, UniqueViolation
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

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
def client(test_db, two_stores, log_in):
    """API client logged in as Alice, member of store A."""
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    with TestClient(app) as test_client:
        log_in(test_client, two_stores.alice)
        yield test_client
    app.dependency_overrides.clear()


def add_product(test_db, store_id, title="Lamp"):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, %s, %s, 'ACTIVE') RETURNING id",
            (store_id, f"p-{uuid4()}", title),
        ).fetchone()[0]


def add_decision(
    test_db,
    store_id,
    type_="reorder",
    numbers=None,
    confidence="high",
    status="pending",
    minutes_ago=0,
    product_id=None,
    reason=None,
):
    """Insert a decision as the owner (no store session needed). Returns its id.

    A profit decision needs a product and a reason (migration 0011): without them,
    a new product is made for it, with reason 'loss'.
    """
    if type_ == "profit" and product_id is None:
        product_id, reason = add_product(test_db, store_id), reason or "loss"
    created_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    decided_at = None if status == "pending" else created_at
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.decisions (store_id, type, numbers, confidence, status,"
            " created_at, decided_at, product_id, reason)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                store_id,
                type_,
                json.dumps(numbers or []),
                confidence,
                status,
                created_at,
                decided_at,
                product_id,
                reason,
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
        "product_id",
        "product_title",
        "reason",
        "variant_id",
        "variant_title",
        "related_product_id",
        "related_product_title",
        "season_unknown",
        "action",  # M-3.5: what approving it did; None here (pending)
    }
    assert body[0]["action"] is None


def test_list_names_the_product_and_the_reason(client, test_db, two_stores):
    lamp = add_product(test_db, two_stores.store_a, "Lamp")
    profit = add_decision(
        test_db, two_stores.store_a, "profit", product_id=lamp, reason="thin_margin"
    )
    other = add_decision(test_db, two_stores.store_a, "reorder", minutes_ago=5)

    body = {d["id"]: d for d in client.get(url(two_stores.store_a)).json()}

    assert (body[str(profit)]["product_id"], body[str(profit)]["product_title"]) == (
        str(lamp),
        "Lamp",
    )
    assert body[str(profit)]["reason"] == "thin_margin"
    # A decision about no product: all three are null.
    assert [body[str(other)][k] for k in ("product_id", "product_title", "reason")] == [
        None,
        None,
        None,
    ]


def test_the_product_title_is_the_current_one(client, test_db, two_stores):
    lamp = add_product(test_db, two_stores.store_a, "Lamp")
    add_decision(test_db, two_stores.store_a, "profit", product_id=lamp, reason="loss")
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.products SET title = 'Desk lamp' WHERE id = %s", (lamp,))
    assert client.get(url(two_stores.store_a)).json()[0]["product_title"] == "Desk lamp"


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
    decision = add_decision(test_db, two_stores.store_a, "profit", numbers=PROFIT_NUMBERS)

    response = client.post(url(two_stores.store_a, decision, "approve"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(decision)
    assert body["status"] == "approved"
    assert body["decided_at"] is not None
    assert body["numbers"] == PROFIT_NUMBERS
    assert (body["product_title"], body["reason"]) == ("Lamp", "loss")  # made by add_decision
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
                " VALUES (%s, 'reorder', 'high')",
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
        ("type, confidence", "'reorder', 'certain'"),
        ("type, confidence, status", "'reorder', 'high', 'maybe'"),
        # pending, but with a decision time
        ("type, confidence, status, decided_at", "'reorder', 'high', 'pending', now()"),
        # approved, but without a decision time
        ("type, confidence, status", "'reorder', 'high', 'approved'"),
        # a reason that is not a lowercase code
        ("type, confidence, reason", "'reorder', 'high', 'Thin margin!'"),
        # profit (M-2.3): no product and no reason
        ("type, confidence", "'profit', 'high'"),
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
                " VALUES (%s, 'reorder', 'high', %s)",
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


# --- profit decisions (M-2.3): a product and a reason ---


@pytest.mark.parametrize(
    "with_product, reason",
    [
        (False, "loss"),  # no product
        (True, None),  # no reason (NULL IN (...) alone would let it through)
        (True, "cheap"),  # not one of the two reasons
    ],
)
def test_database_refuses_a_profit_decision_without_product_or_known_reason(
    test_db, two_stores, with_product, reason
):
    product = add_product(test_db, two_stores.store_a) if with_product else None
    with psycopg.connect(test_db.admin) as conn:
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO core.decisions (store_id, type, confidence, product_id, reason)"
                " VALUES (%s, 'profit', 'high', %s, %s)",
                (two_stores.store_a, product, reason),
            )


def test_database_refuses_a_second_pending_decision_for_the_same_product_and_reason(
    test_db, two_stores
):
    lamp = add_product(test_db, two_stores.store_a)
    add_decision(test_db, two_stores.store_a, "profit", product_id=lamp, reason="loss")
    with pytest.raises(UniqueViolation):
        add_decision(test_db, two_stores.store_a, "profit", product_id=lamp, reason="loss")


def test_same_product_and_reason_is_fine_once_the_first_is_decided(test_db, two_stores):
    lamp = add_product(test_db, two_stores.store_a)
    add_decision(
        test_db, two_stores.store_a, "profit", product_id=lamp, reason="loss", status="rejected"
    )
    add_decision(test_db, two_stores.store_a, "profit", product_id=lamp, reason="loss")
    # Another reason, or a decision with no product, never clashes either.
    add_decision(test_db, two_stores.store_a, "profit", product_id=lamp, reason="thin_margin")
    add_decision(test_db, two_stores.store_a, "reorder")
    add_decision(test_db, two_stores.store_a, "reorder")


def test_a_deleted_product_takes_its_decisions_with_it(test_db, two_stores):
    lamp = add_product(test_db, two_stores.store_a)
    decision = add_decision(test_db, two_stores.store_a, "profit", product_id=lamp, reason="loss")
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("DELETE FROM core.products WHERE id = %s", (lamp,))
    assert saved(test_db, decision) is None


# --- decision kinds (S-3.4 / M-3.4, migration 0014): variant, bundle partner ---


def add_variant(test_db, store_id, product_id, title="Large"):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, %s, %s, 10, true) RETURNING id",
            (store_id, product_id, f"v-{uuid4()}", title),
        ).fetchone()[0]


def insert_kind(test_db, store_id, type_, reason, product=None, variant=None, related=None):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.decisions (store_id, type, confidence, reason, product_id,"
            " variant_id, related_product_id) VALUES (%s, %s, 'high', %s, %s, %s, %s)"
            " RETURNING id",
            (store_id, type_, reason, product, variant, related),
        ).fetchone()[0]


def test_the_list_names_the_variant_and_the_bundle_partner(client, test_db, two_stores):
    shirt = add_product(test_db, two_stores.store_a, "Shirt")
    large = add_variant(test_db, two_stores.store_a, shirt, "Large")
    case = add_product(test_db, two_stores.store_a, "Phone case")
    charger = add_product(test_db, two_stores.store_a, "Charger")
    reorder = insert_kind(test_db, two_stores.store_a, "reorder", "reorder", shirt, large)
    bundle = insert_kind(test_db, two_stores.store_a, "dead_stock", "bundle", case, None, charger)

    body = {d["id"]: d for d in client.get(url(two_stores.store_a)).json()}

    keys = (
        "product_title",
        "variant_id",
        "variant_title",
        "related_product_id",
        "related_product_title",
    )
    assert [body[str(reorder)][k] for k in keys] == ["Shirt", str(large), "Large", None, None]
    assert [body[str(bundle)][k] for k in keys] == [
        "Phone case",
        None,
        None,
        str(charger),
        "Charger",
    ]


@pytest.mark.parametrize(
    "type_, reason, parts",
    [
        ("reorder", "loss", "pv"),  # a profit reason on a reorder
        ("profit", "reorder", "p"),  # a reorder reason on a profit decision
        ("dead_stock", "reorder_capped", "p"),
        ("promote", "discount", "p"),
        ("reorder", "reorder", "p"),  # a reorder with a reason needs its variant
        ("reorder", "reorder_capped", ""),
        ("dead_stock", "discount", ""),  # dead stock with a reason needs its product
        ("dead_stock", "bundle", "p"),  # a bundle needs its partner
        ("dead_stock", "discount", "pr"),  # only a bundle has a partner
        ("dead_stock", "bundle", "ps"),  # the partner is never the product itself
        ("profit", "loss", "pv"),  # a variant only on a reorder
    ],
)
def test_database_refuses_a_decision_of_the_wrong_kind(test_db, two_stores, type_, reason, parts):
    product = add_product(test_db, two_stores.store_a)
    variant = add_variant(test_db, two_stores.store_a, product)
    partner = add_product(test_db, two_stores.store_a, "Partner")
    related = partner if "r" in parts else product if "s" in parts else None
    with pytest.raises(CheckViolation):
        insert_kind(
            test_db,
            two_stores.store_a,
            type_,
            reason,
            product if "p" in parts else None,
            variant if "v" in parts else None,
            related,
        )


def test_database_accepts_every_kind_of_the_architecture(test_db, two_stores):
    product = add_product(test_db, two_stores.store_a)
    variant = add_variant(test_db, two_stores.store_a, product)
    partner = add_product(test_db, two_stores.store_a, "Partner")
    store = two_stores.store_a
    insert_kind(test_db, store, "reorder", "reorder", product, variant)
    # One pending per variant (fix round 1): the other reason on another variant.
    other = add_variant(test_db, store, product, "Small")
    insert_kind(test_db, store, "reorder", "reorder_capped", product, other)
    for reason in ("loss", "thin_margin", "stop_selling", "cost_rise"):
        insert_kind(test_db, store, "profit", reason, product)
    insert_kind(test_db, store, "dead_stock", "discount", product)
    # One pending per product: the bundle on the partner's own card here.
    insert_kind(test_db, store, "dead_stock", "bundle", partner, None, product)
    insert_kind(test_db, store, "promote", "promote", product)


def test_two_variants_of_one_product_each_have_one_pending_reorder(test_db, two_stores):
    product = add_product(test_db, two_stores.store_a)
    small = add_variant(test_db, two_stores.store_a, product, "S")
    large = add_variant(test_db, two_stores.store_a, product, "L")
    insert_kind(test_db, two_stores.store_a, "reorder", "reorder", product, small)
    insert_kind(test_db, two_stores.store_a, "reorder", "reorder", product, large)
    with pytest.raises(UniqueViolation):
        insert_kind(test_db, two_stores.store_a, "reorder", "reorder", product, small)


def test_a_deleted_variant_or_partner_takes_its_decision_with_it(test_db, two_stores):
    product = add_product(test_db, two_stores.store_a)
    variant = add_variant(test_db, two_stores.store_a, product)
    partner = add_product(test_db, two_stores.store_a, "Partner")
    reorder = insert_kind(test_db, two_stores.store_a, "reorder", "reorder", product, variant)
    bundle = insert_kind(
        test_db, two_stores.store_a, "dead_stock", "bundle", product, None, partner
    )
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("DELETE FROM core.variants WHERE id = %s", (variant,))
        conn.execute("DELETE FROM core.products WHERE id = %s", (partner,))
    assert saved(test_db, reorder) is None and saved(test_db, bundle) is None


def test_one_pending_dead_stock_decision_per_product_although_it_has_no_variant(
    test_db, two_stores
):
    # variant_id is NULL for dead stock (and profit): the index treats NULLs as equal.
    product = add_product(test_db, two_stores.store_a)
    insert_kind(test_db, two_stores.store_a, "dead_stock", "discount", product)
    with pytest.raises(UniqueViolation):
        insert_kind(test_db, two_stores.store_a, "dead_stock", "discount", product)


@pytest.mark.parametrize(
    "type_, first, second",
    [("reorder", "reorder", "reorder_capped"), ("dead_stock", "discount", "bundle")],
)
def test_one_pending_question_per_subject_whatever_its_reason(
    test_db, two_stores, type_, first, second
):
    """Fix round 1: a reason flip updates the same row; a second pending row with the
    other reason is refused by the database."""
    product = add_product(test_db, two_stores.store_a)
    variant = add_variant(test_db, two_stores.store_a, product) if type_ == "reorder" else None
    partner = add_product(test_db, two_stores.store_a, "Partner")
    related = lambda reason: partner if reason == "bundle" else None  # noqa: E731
    insert_kind(test_db, two_stores.store_a, type_, first, product, variant, related(first))
    with pytest.raises(UniqueViolation):
        insert_kind(test_db, two_stores.store_a, type_, second, product, variant, related(second))


def test_profit_still_has_one_pending_per_reason(test_db, two_stores):
    product = add_product(test_db, two_stores.store_a)
    insert_kind(test_db, two_stores.store_a, "profit", "loss", product)
    insert_kind(
        test_db, two_stores.store_a, "profit", "thin_margin", product
    )  # allowed, as in 0011


def test_season_unknown_is_only_for_reorder(test_db, two_stores):
    product = add_product(test_db, two_stores.store_a)
    with psycopg.connect(test_db.admin) as conn:
        with pytest.raises(CheckViolation):
            conn.execute(
                "INSERT INTO core.decisions (store_id, type, confidence, product_id, reason,"
                " season_unknown) VALUES (%s, 'dead_stock', 'low', %s, 'discount', true)",
                (two_stores.store_a, product),
            )
