"""The profit screen API (M-2.2): GET /stores/{store_id}/profit.

Real database (aiaxon_test). Alice is a member of store A, Bob of store B
(`two_stores` in conftest.py); both stores are in Asia/Jerusalem (UTC+2 in
December) and sell in ILS. Rows are inserted with the owner connection, the
clock is set to NOW, and every expected number was calculated by hand.

Profit here = what the customer paid without VAT, after discounts − purchase cost.
Returns, shipping and fees are not part of it (M-2.4).
"""

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.stats.routes import get_now

# The same clock and row helpers as the stats screen: same period rules.
from tests.test_stats_api import NOW, Rows, utc


@pytest.fixture
def clients(test_db, two_stores, log_in):
    """clients(account_id): a new API client logged in as that account, clock at NOW."""
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_now] = lambda: NOW
    opened = []

    def make(account_id):
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        log_in(client, account_id)
        return client

    yield make
    for client in opened:
        client.__exit__(None, None, None)
    app.dependency_overrides.clear()


class CostRows(Rows):
    def cost(self, variant_id, cost, source, valid_from=None, valid_to=None, store_id=None):
        self.conn.execute(
            "INSERT INTO core.variant_costs (store_id, variant_id, cost, source, valid_from,"
            " valid_to) VALUES (%s, %s, %s, %s, %s, %s)",
            (
                store_id or self.store_id,
                variant_id,
                cost,
                source,
                valid_from and utc(valid_from),
                valid_to and utc(valid_to),
            ),
        )


@pytest.fixture
def store_data(test_db, two_stores):
    """Store A: products with a cost change, a loss, a thin margin and missing costs.
    Store B: one product with a cost. "Last 7 days" = 2026-12-09 .. 2026-12-15."""
    with psycopg.connect(test_db.admin) as conn:
        a = CostRows(conn, two_stores.store_a)
        a.sync("history", "2025-12-15 22:30", "2026-12-16 08:00")

        shirt = a.product("Shirt")
        shirt_v = a.variant(shirt)
        # The store's cost 80 until Dec 12 00:00 UTC, then the owner typed 85.
        a.cost(shirt_v, "80", "store", None, "2026-12-12 00:00")
        a.cost(shirt_v, "85", "manual", "2026-12-12 00:00", None)
        # 117.00 incl. VAT, tax 17.85 -> 99.15 without VAT, cost 80 (before the change).
        a.line(a.order("2026-12-10 10:00"), shirt_v, 1, "117.00", "0", "17.85")
        # The same price after the change: cost 85.
        a.line(a.order("2026-12-13 10:00"), shirt_v, 1, "117.00", "0", "17.85")
        # 00:10 in Jerusalem on 2026-12-16, today: not counted.
        a.line(a.order("2026-12-15 22:10"), shirt_v, 1, "117.00", "0", "17.85")

        mug = a.product("Mug")
        mug_v = a.variant(mug)
        a.cost(mug_v, "46", "csv")
        # 2 × 59.00 = 118.00, tax 18.00 -> 100.00; cost 2 × 46 = 92 -> profit 8.00 (8%).
        a.line(a.order("2026-12-11 10:00"), mug_v, 2, "59.00", "0", "18.00")

        lamp = a.product("Lamp")
        lamp_v = a.variant(lamp)
        a.cost(lamp_v, "60", "manual")
        # 59.00, tax 9.00 -> 50.00; cost 60 -> profit −10.00.
        a.line(a.order("2026-12-12 10:00"), lamp_v, 1, "59.00", "0", "9.00")
        # A test order inside the period: not counted.
        a.line(a.order("2026-12-12 11:00", is_test=True), lamp_v, 5, "59.00", "0", "45.00")

        cap = a.product("Cap")
        cap_v = a.variant(cap)  # no cost in store A
        # 23.60, tax 3.60 -> 20.00; no cost -> no profit.
        a.line(a.order("2026-12-14 10:00"), cap_v, 1, "23.60", "0", "3.60")
        # A cost row of store B for store A's cap (made by hand, against the rules):
        # store A must never see it, so the cap stays without a cost.
        a.cost(cap_v, "1", "manual", store_id=two_stores.store_b)

        # A deleted variant: no cost can ever be entered for it.
        a.line(
            a.order("2026-12-14 11:00"),
            None,
            1,
            "23.60",
            "0",
            "3.60",
            product_platform_id="gid://shopify/Product/9",
            title="Old hat",
        )

        b = CostRows(conn, two_stores.store_b)
        b_v = b.variant(b.product("B secret"))
        b.cost(b_v, "60", "store")
        # 118.00, tax 18.00 -> 100.00; cost 60 -> profit 40.00 (40%).
        b.line(b.order("2026-12-14 10:00"), b_v, 1, "118.00", "0", "18.00")
    two_stores.ids = {
        "shirt": str(shirt),
        "mug": str(mug),
        "lamp": str(lamp),
        "cap": str(cap),
        "cap_v": str(cap_v),
    }
    return two_stores


def test_member_gets_the_profit_per_product(clients, store_data):
    response = clients(store_data.alice).get(f"/stores/{store_data.store_a}/profit?days=7")
    assert response.status_code == 200
    body = response.json()
    ids = store_data.ids

    assert (body["currency"], body["timezone"]) == ("ILS", "Asia/Jerusalem")
    assert (body["from"], body["to"]) == ("2026-12-09", "2026-12-15")
    assert (body["complete"], body["history_from"]) == (True, "2025-12-16")
    assert body["synced_at"] == "2026-12-16T08:00:00Z"
    assert body["thin_margin"] == "10"
    assert body["vat"] == [{"valid_from": "2025-01-01", "rate": "18"}]

    assert body["products"] == [
        {  # loss first
            "product_id": ids["lamp"],
            "title": "Lamp",
            "deleted": False,
            "units": 1,  # the 5 of the test order are not counted
            "revenue": "50.00",
            "cost": "60.00",
            "profit": "-10.00",
            "margin": "-20.0",  # −10 / 50
            "flag": "loss",
            "units_without_cost": 0,
            "cost_sources": ["manual"],
            "missing_variants": [],
        },
        {
            "product_id": ids["mug"],
            "title": "Mug",
            "deleted": False,
            "units": 2,
            "revenue": "100.00",
            "cost": "92.00",
            "profit": "8.00",
            "margin": "8.0",  # under 10%
            "flag": "thin",
            "units_without_cost": 0,
            "cost_sources": ["csv"],
            "missing_variants": [],
        },
        {  # no cost: same revenue as the old hat, so by title
            "product_id": ids["cap"],
            "title": "Cap",
            "deleted": False,
            "units": 1,
            "revenue": "20.00",
            "cost": None,
            "profit": None,
            "margin": None,
            "flag": "no_cost",
            "units_without_cost": 1,
            "cost_sources": [],  # store B's cost row is invisible here
            "missing_variants": [ids["cap_v"]],  # the screen sends the owner to Costs
        },
        {
            "product_id": None,
            "title": "Old hat",
            "deleted": True,
            "units": 1,
            "revenue": "20.00",
            "cost": None,
            "profit": None,
            "margin": None,
            "flag": "no_cost",
            "units_without_cost": 1,
            "cost_sources": [],
            "missing_variants": [],  # no variant: nothing to enter a cost for
        },
        {
            "product_id": ids["shirt"],
            "title": "Shirt",
            "deleted": False,
            "units": 2,  # today's sale is not counted
            "revenue": "198.30",  # 99.15 + 99.15
            "cost": "165.00",  # 80 before the change + 85 after it
            "profit": "33.30",
            "margin": "16.8",  # 33.30 / 198.30 = 0.16792...
            "flag": "ok",
            "units_without_cost": 0,
            "cost_sources": ["manual", "store"],
            "missing_variants": [],
        },
    ]

    assert body["totals"] == {
        "revenue": "388.30",  # 50.00 + 100.00 + 20.00 + 20.00 + 198.30
        "cost": None,  # two products have no cost: no total profit
        "profit": None,
        "margin": None,
        "flag": "no_cost",
        "products": 5,
        "products_without_cost": 2,
        "products_needing_cost": 1,  # only Cap: Old hat's variant was deleted
    }


def test_totals_when_every_cost_is_known(clients, store_data):
    # Store B: revenue 100.00, cost 60, profit 40.00, margin 40%.
    body = clients(store_data.bob).get(f"/stores/{store_data.store_b}/profit?days=7").json()
    assert [r["title"] for r in body["products"]] == ["B secret"]
    assert body["products"][0]["cost_sources"] == ["store"]
    assert body["totals"] == {
        "revenue": "100.00",
        "cost": "60.00",
        "profit": "40.00",
        "margin": "40.0",
        "flag": "ok",
        "products": 1,
        "products_without_cost": 0,
        "products_needing_cost": 0,
    }


def test_one_store_never_sees_another_stores_profit(clients, store_data):
    body = clients(store_data.alice).get(f"/stores/{store_data.store_a}/profit?days=7").json()
    assert "B secret" not in {r["title"] for r in body["products"]}


def test_non_member_gets_404(clients, store_data):
    response = clients(store_data.bob).get(f"/stores/{store_data.store_a}/profit")
    assert response.status_code == 404
    assert response.json() == {"detail": "store_not_found"}


def test_only_7_30_90_or_365_days(clients, store_data):
    response = clients(store_data.alice).get(f"/stores/{store_data.store_a}/profit?days=12")
    assert response.status_code == 422


def test_default_period_is_30_days(clients, store_data):
    body = clients(store_data.alice).get(f"/stores/{store_data.store_a}/profit").json()
    assert (body["from"], body["to"]) == ("2026-11-16", "2026-12-15")


def test_empty_period(clients, two_stores):
    body = clients(two_stores.alice).get(f"/stores/{two_stores.store_a}/profit").json()
    assert body["products"] == []
    assert body["totals"] == {
        "revenue": "0.00",
        "cost": "0.00",
        "profit": "0.00",
        "margin": None,
        "flag": "ok",
        "products": 0,
        "products_without_cost": 0,
        "products_needing_cost": 0,
    }
    assert (body["history_from"], body["synced_at"], body["complete"]) == (None, None, False)
