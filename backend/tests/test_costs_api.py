"""The purchase costs API (M-1.4): list, history, manual entry, CSV template and upload.

Real database (aiaxon_test). Alice is a member of store A, Bob of store B
(`two_stores` in conftest.py). Rows are inserted with the owner connection and
the clock is set to NOW.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.costs.routes import MAX_CSV_BYTES
from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.stats.routes import get_now

NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


@pytest.fixture
def clients(test_db, two_stores, log_in):
    """clients(account_id): a new API client logged in as that account, clock at NOW."""
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    clock = {"now": NOW}
    app.dependency_overrides[get_now] = lambda: clock["now"]
    opened = []

    def make(account_id):
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        log_in(client, account_id)
        return client

    make.clock = clock
    yield make
    for client in opened:
        client.__exit__(None, None, None)
    app.dependency_overrides.clear()


def add_variant(test_db, store_id, product_title, variant_title="Default", sku=None, **extra):
    """One product with one variant; returns (product_id, variant_id)."""
    with psycopg.connect(test_db.admin) as conn:
        product = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status, deleted_at)"
            " VALUES (%s, %s, %s, 'ACTIVE', %s) RETURNING id",
            (store_id, f"p-{uuid4()}", product_title, NOW if extra.get("deleted") else None),
        ).fetchone()[0]
        variant = conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, sku, price,"
            " tracked) VALUES (%s, %s, %s, %s, %s, 10, true) RETURNING id",
            (store_id, product, f"v-{uuid4()}", variant_title, sku),
        ).fetchone()[0]
    return product, variant


def cost_rows(test_db):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT variant_id, cost, source, valid_from, valid_to, entered_by"
            " FROM core.variant_costs ORDER BY created_at, valid_from NULLS FIRST"
        ).fetchall()


def put(client, store_id, items):
    return client.put(f"/stores/{store_id}/costs", json={"costs": items})


# ---- list ----------------------------------------------------------------------


def test_list_marks_variants_without_a_cost(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    _, shirt = add_variant(test_db, store, "חולצה", sku="SHIRT-1")
    umbrella_product, umbrella = add_variant(test_db, store, "Umbrella", "Black", sku="UMB-1")
    add_variant(test_db, store, "Old thing", deleted=True)  # deleted: not listed
    add_variant(test_db, two_stores.store_b, "Bob's product")  # another store: not listed
    assert put(alice, store, [{"variant_id": str(umbrella), "cost": "85.5"}]).status_code == 200

    response = alice.get(f"/stores/{store}/costs")
    assert response.status_code == 200
    body = response.json()
    assert body["counts"] == {"variants": 2, "with_cost": 1, "missing": 1}
    assert body["timezone"]  # the store's zone, so the screen shows its dates there
    assert [(v["product_title"], v["cost"]) for v in body["variants"]] == [
        ("Umbrella", "85.50"),  # sorted by product title ("U" before Hebrew letters)
        ("חולצה", None),  # missing cost: null, never 0
    ]
    first = body["variants"][0]
    assert first == {
        "variant_id": str(umbrella),
        "product_id": str(umbrella_product),
        "product_title": "Umbrella",
        "variant_title": "Black",
        "sku": "UMB-1",
        "product_status": "ACTIVE",
        "cost": "85.50",
        "source": "manual",
        "since": None,  # the first cost: from the start
        "entered_at": first["entered_at"],
    }
    assert first["entered_at"].endswith("Z")
    assert body["variants"][1]["source"] is None and body["variants"][1]["since"] is None
    assert body["variants"][1]["variant_id"] == str(shirt)


def test_a_cost_with_four_decimals_is_shown_without_rounding(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    _, variant = add_variant(test_db, two_stores.store_a, "Umbrella")
    with psycopg.connect(test_db.admin) as conn:  # a cost from Shopify can have more decimals
        conn.execute(
            "INSERT INTO core.variant_costs (store_id, variant_id, cost, source)"
            " VALUES (%s, %s, 12.3456, 'store')",
            (two_stores.store_a, variant),
        )
    (row,) = alice.get(f"/stores/{two_stores.store_a}/costs").json()["variants"]
    assert row["cost"] == "12.3456"


# ---- manual entry --------------------------------------------------------------


def test_put_saves_costs_with_history(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    _, variant = add_variant(test_db, store, "Umbrella")
    assert put(alice, store, [{"variant_id": str(variant), "cost": "20"}]).json() == {
        "saved": 1,
        "unchanged": 0,
    }
    later = NOW + timedelta(days=2)
    clients.clock["now"] = later
    assert put(alice, store, [{"variant_id": str(variant), "cost": "22.50"}]).json() == {
        "saved": 1,
        "unchanged": 0,
    }
    assert [row[1:] for row in cost_rows(test_db)] == [
        (Decimal("20.0000"), "manual", None, later, two_stores.alice),
        (Decimal("22.5000"), "manual", later, None, two_stores.alice),
    ]

    history = alice.get(f"/stores/{store}/costs/{variant}/history").json()
    assert [(h["cost"], h["source"], h["valid_from"], h["valid_to"]) for h in history] == [
        ("22.50", "manual", "2026-12-18T10:00:00Z", None),  # newest first
        ("20.00", "manual", None, "2026-12-18T10:00:00Z"),
    ]
    assert all(h["entered_at"].endswith("Z") for h in history)

    listed = alice.get(f"/stores/{store}/costs").json()["variants"][0]
    assert (listed["cost"], listed["since"]) == ("22.50", "2026-12-18T10:00:00Z")


def test_the_same_cost_again_changes_nothing(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    _, variant = add_variant(test_db, two_stores.store_a, "Umbrella")
    put(alice, two_stores.store_a, [{"variant_id": str(variant), "cost": "20"}])
    again = put(alice, two_stores.store_a, [{"variant_id": str(variant), "cost": "20.00"}])
    assert again.json() == {"saved": 0, "unchanged": 1}
    assert len(cost_rows(test_db)) == 1


def test_one_bad_cost_saves_nothing(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    _, good = add_variant(test_db, store, "Umbrella")
    _, bad = add_variant(test_db, store, "Shirt")
    response = put(
        alice,
        store,
        [{"variant_id": str(good), "cost": "20"}, {"variant_id": str(bad), "cost": "-3"}],
    )
    assert response.status_code == 422
    assert response.json() == {"detail": {"errors": [{"variant_id": str(bad), "code": "negative"}]}}
    assert cost_rows(test_db) == []


def test_another_stores_variant_is_not_found_and_nothing_is_saved(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    _, mine = add_variant(test_db, two_stores.store_a, "Umbrella")
    _, bobs = add_variant(test_db, two_stores.store_b, "Bob's umbrella")
    response = put(
        alice,
        two_stores.store_a,
        [{"variant_id": str(mine), "cost": "20"}, {"variant_id": str(bobs), "cost": "1"}],
    )
    assert response.status_code == 422
    assert response.json()["detail"]["errors"] == [{"variant_id": str(bobs), "code": "not_found"}]
    assert cost_rows(test_db) == []
    # And Bob's variant history is not visible from store A either.
    assert alice.get(f"/stores/{two_stores.store_a}/costs/{bobs}/history").status_code == 404


def test_the_same_variant_twice_is_a_duplicate(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    _, variant = add_variant(test_db, two_stores.store_a, "Umbrella")
    item = {"variant_id": str(variant), "cost": "20"}
    response = put(alice, two_stores.store_a, [item, item])
    assert response.status_code == 422
    assert response.json()["detail"]["errors"] == [
        {"variant_id": str(variant), "code": "duplicate"}
    ]


def test_a_cost_must_be_sent_as_text_not_a_number(clients, two_stores, test_db):
    # A JSON number may become a float on the way (0.1 + 0.2 ...): refused.
    alice = clients(two_stores.alice)
    _, variant = add_variant(test_db, two_stores.store_a, "Umbrella")
    response = put(alice, two_stores.store_a, [{"variant_id": str(variant), "cost": 20.5}])
    assert response.status_code == 422
    assert cost_rows(test_db) == []


def test_a_non_member_gets_404_everywhere(clients, two_stores, test_db):
    bob = clients(two_stores.bob)
    store = two_stores.store_a
    _, variant = add_variant(test_db, store, "Umbrella")
    assert bob.get(f"/stores/{store}/costs").status_code == 404
    assert bob.get(f"/stores/{store}/costs/{variant}/history").status_code == 404
    assert bob.get(f"/stores/{store}/costs/template.csv").status_code == 404
    assert put(bob, store, [{"variant_id": str(variant), "cost": "1"}]).status_code == 404
    upload = bob.post(f"/stores/{store}/costs/csv", content=f"variant_id,cost\n{variant},1\n")
    assert upload.status_code == 404
    assert cost_rows(test_db) == []


def test_not_logged_in_is_refused(clients, two_stores):
    client = TestClient(app)
    assert client.get(f"/stores/{two_stores.store_a}/costs").status_code == 401


# ---- CSV -----------------------------------------------------------------------


def test_template_lists_the_variants_with_their_costs(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    _, umbrella = add_variant(test_db, store, "Umbrella", "Black", sku="UMB-1")
    _, evil = add_variant(test_db, store, "=HYPERLINK(1)", "-big", sku="@sku")
    put(alice, store, [{"variant_id": str(umbrella), "cost": "85.5"}])

    response = alice.get(f"/stores/{store}/costs/template.csv")
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="costs.csv"'
    assert response.content.startswith(b"\xef\xbb\xbf")  # BOM: Excel then reads Hebrew right
    lines = response.content.decode("utf-8-sig").splitlines()
    assert lines == [
        "variant_id,sku,product,variant,cost",
        f"{evil},'@sku,'=HYPERLINK(1),'-big,",  # formula guard; no cost: empty
        f"{umbrella},UMB-1,Umbrella,Black,85.50",
    ]


def test_the_template_can_be_uploaded_back_unchanged(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    _, umbrella = add_variant(test_db, store, "Umbrella", sku="-UMB")
    _, shirt = add_variant(test_db, store, "Shirt")
    put(alice, store, [{"variant_id": str(umbrella), "cost": "85.5"}])
    template = alice.get(f"/stores/{store}/costs/template.csv").content
    response = alice.post(f"/stores/{store}/costs/csv", content=template)
    assert response.json() == {"saved": 0, "unchanged": 1, "skipped": 1}


def test_csv_upload_of_50_costs_saves_50(clients, two_stores, test_db):
    """Done when (M-1.4): 50 costs entered in under 10 minutes = one file, one upload."""
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    for n in range(50):
        add_variant(test_db, store, f"Product {n:02}", sku=f"SKU-{n:02}")
    rows = "".join(f"SKU-{n:02};{n}.{n % 10}0\n" for n in range(50))
    response = alice.post(
        f"/stores/{store}/costs/csv",
        content=("﻿sku;cost\n" + rows).encode(),
        headers={"content-type": "text/csv"},
    )
    assert response.status_code == 200
    assert response.json() == {"saved": 50, "unchanged": 0, "skipped": 0}
    rows_saved = cost_rows(test_db)
    assert len(rows_saved) == 50
    assert {row[2] for row in rows_saved} == {"csv"}
    assert {row[5] for row in rows_saved} == {two_stores.alice}
    listed = alice.get(f"/stores/{store}/costs").json()
    assert listed["counts"] == {"variants": 50, "with_cost": 50, "missing": 0}
    assert listed["variants"][7]["cost"] == "7.70"


def test_csv_with_one_error_saves_nothing(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    store = two_stores.store_a
    add_variant(test_db, store, "Umbrella", sku="UMB-1")
    add_variant(test_db, store, "Shirt", sku="SHIRT-1")
    response = alice.post(
        f"/stores/{store}/costs/csv", content="sku,cost\nUMB-1,10\nSHIRT-1,1.234\nNOPE,1\n"
    )
    assert response.status_code == 422
    assert response.json() == {
        "detail": {
            "errors": [
                {"line": 3, "code": "too_many_decimals"},
                {"line": 4, "code": "not_found"},
            ]
        }
    }
    assert cost_rows(test_db) == []


def test_a_bad_csv_header_is_one_error(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    response = alice.post(f"/stores/{two_stores.store_a}/costs/csv", content="name,price\n")
    assert response.status_code == 422
    assert response.json()["detail"]["errors"] == [{"line": 1, "code": "header"}]


def test_a_csv_bigger_than_the_limit_is_refused(clients, two_stores, test_db):
    alice = clients(two_stores.alice)
    response = alice.post(
        f"/stores/{two_stores.store_a}/costs/csv", content=b"x" * (MAX_CSV_BYTES + 1)
    )
    assert response.status_code == 413
