"""The profit screen API (M-2.2): GET /stores/{store_id}/profit.

Real database (aiaxon_test). Alice is a member of store A, Bob of store B
(`two_stores` in conftest.py); both stores are in Asia/Jerusalem (UTC+2 in
December) and sell in ILS. Rows are inserted with the owner connection, the
clock is set to NOW, and every expected number was calculated by hand.

Profit here = what the customer paid without VAT, after discounts − purchase cost.
Returns, shipping and fees are not part of it: they are in "contribution" (M-2.4).
"""

from uuid import uuid4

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


def contribution(amount, margin, missing, returns="0.00", restocked="0.00", **known):
    """The expected "contribution" of a product with no return and, unless given,
    neither shipping nor fees known (the rows below have no shipping setting and
    orders synced before M-2.4)."""
    return {
        "returns": returns,
        "returned_units": known.get("returned_units", 0),
        "restocked_cost": restocked,
        "shipping": known.get("shipping"),
        "payment_fees": known.get("payment_fees"),
        "amount": amount,
        "margin": margin,
        "missing": missing,
    }


NOTHING_KNOWN = ["payment_fees", "shipping_cost"]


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
    assert body["shipping_cost"] == {"cost": None, "since": None}  # not entered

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
            # No return, no shipping or fees known: the same as the profit.
            "contribution": contribution("-10.00", "-20.0", NOTHING_KNOWN),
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
            "contribution": contribution("8.00", "8.0", NOTHING_KNOWN),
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
            "contribution": contribution(None, None, ["cost", *NOTHING_KNOWN]),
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
            "contribution": contribution(None, None, ["cost", *NOTHING_KNOWN]),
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
            "contribution": contribution("33.30", "16.8", NOTHING_KNOWN),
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
        "contribution": {
            **contribution(None, None, ["cost", *NOTHING_KNOWN]),
            "orders": 6,  # shirt 2, mug, lamp, cap, old hat (test and today's not counted)
            "orders_without_fees": 6,
            "orders_without_shipping": 6,
        },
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
        "contribution": {
            **contribution("40.00", "40.0", NOTHING_KNOWN),
            "orders": 1,
            "orders_without_fees": 1,
            "orders_without_shipping": 1,
        },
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
        "contribution": {
            **contribution(
                "0.00", None, [], shipping="0.00", payment_fees="0.00"
            ),  # nothing sold: nothing missing
            "orders": 0,
            "orders_without_fees": 0,
            "orders_without_shipping": 0,
        },
    }
    assert body["shipping_cost"] == {"cost": None, "since": None}
    assert (body["history_from"], body["synced_at"], body["complete"]) == (None, None, False)


# ---- Full contribution margin (M-2.4) --------------------------------------------


class ContributionRows(CostRows):
    def sale(self, processed_at, shipping, shipping_tax, shipping_lines, fees, refunded="0"):
        """An order synced with M-2.4: shipping lines, payment fees (None = not known),
        no shipping refunded. `refunded` is the order's total_refunded."""
        order_id = self.order(processed_at, shipping, shipping_tax)
        self.conn.execute(
            "UPDATE core.orders SET shipping_lines = %s, payment_fees = %s,"
            " shipping_refunded = 0, total_refunded = %s WHERE id = %s",
            (shipping_lines, fees, refunded, order_id),
        )
        return order_id

    def returned(self, order_id, line_id, refunded_at, quantity, subtotal, tax, restocked):
        self.conn.execute(
            "INSERT INTO core.refund_lines (store_id, order_id, order_line_id, platform_id,"
            " refund_platform_id, refunded_at, quantity, subtotal, tax, restocked)"
            " VALUES (%s, %s, %s, %s, 'r', %s, %s, %s, %s, %s)",
            (
                self.store_id,
                order_id,
                line_id,
                f"rl-{uuid4()}",
                utc(refunded_at),
                quantity,
                subtotal,
                tax,
                restocked,
            ),
        )

    def delivery_cost(self, cost, valid_from=None, valid_to=None):
        self.conn.execute(
            "INSERT INTO core.shipping_costs (store_id, cost, valid_from, valid_to)"
            " VALUES (%s, %s, %s, %s)",
            (self.store_id, cost, valid_from and utc(valid_from), valid_to and utc(valid_to)),
        )


@pytest.fixture
def margin_data(test_db, two_stores):
    """Store A, "last 7 days" = 2026-12-09 .. 2026-12-15. One delivery cost 20 until
    Dec 12, then 25. Shirt costs 30, mug 20. Every number below calculated by hand."""
    with psycopg.connect(test_db.admin) as conn:
        a = ContributionRows(conn, two_stores.store_a)
        a.sync("history", "2025-12-15 22:30", "2026-12-16 08:00")
        a.delivery_cost("20", None, "2026-12-12 00:00")
        a.delivery_cost("25", "2026-12-12 00:00", None)
        shirt_v = a.variant(a.product("Shirt"))
        a.cost(shirt_v, "30", "manual")
        mug_v = a.variant(a.product("Mug"))
        a.cost(mug_v, "20", "manual")

        # Order 1, Dec 10, Shopify Payments (fees 4.50 known).
        #   shirt 2 × 59.00, VAT 18.00 -> 100.00; mug 59.00, VAT 9.00 -> 50.00
        #   shipping 30.00 incl. VAT 4.58 -> 25.42 − delivery 20 = 5.42 -> 3.61 / 1.81
        #   fees 4.50 -> 3.00 / 1.50
        #   one shirt returned on Dec 20 (after the period: still counted, it was sold
        #   in it), back in stock: 59.00 − 9.00 = 50.00 returned, its cost 30 comes back.
        first = a.sale("2026-12-10 10:00", "30.00", "4.58", 1, "4.50", refunded="59.00")
        shirt_line = a.line(first, shirt_v, 2, "59.00", "0", "18.00")
        a.line(first, mug_v, 1, "59.00", "0", "9.00")
        a.returned(first, shirt_line, "2026-12-20 09:00", 1, "59.00", "9.00", True)

        # Order 2, Dec 13 (delivery now 25), paid by bank transfer: fees not known.
        #   mug 50.00; shipping 35.40 incl. VAT 5.40 -> 30.00 − 25 = 5.00
        #   the mug came back broken (not restocked): 50.00 returned, nothing back.
        second = a.sale("2026-12-13 10:00", "35.40", "5.40", 1, None, refunded="59.00")
        mug_line = a.line(second, mug_v, 1, "59.00", "0", "9.00")
        a.returned(second, mug_line, "2026-12-14 09:00", 1, "59.00", "9.00", False)

        # Order 3, Dec 14, synced before M-2.4: shipping lines not known. Fees 1.20.
        #   shirt 59.00, VAT 9.00 -> 50.00
        third = a.sale("2026-12-14 10:00", "0", "0", None, "1.20")
        a.line(third, shirt_v, 1, "59.00", "0", "9.00")

        # Sold before the period, returned in it: not this period's sale, not counted.
        old = a.sale("2026-12-01 10:00", "0", "0", 0, "0")
        old_line = a.line(old, shirt_v, 1, "59.00", "0", "9.00")
        a.returned(old, old_line, "2026-12-11 09:00", 1, "59.00", "9.00", False)

        # Store B: its own delivery cost and a return written (against the rules) on
        # store A's order line. Store A must never see or count either.
        b = ContributionRows(conn, two_stores.store_b)
        b.delivery_cost("999")
        b.returned(first, shirt_line, "2026-12-12 09:00", 1, "590.00", "90.00", False)
    two_stores.shirt_line = shirt_line
    two_stores.second = second
    return two_stores


def test_contribution_margin_per_product_and_total(clients, margin_data):
    body = clients(margin_data.alice).get(f"/stores/{margin_data.store_a}/profit?days=7").json()
    assert body["shipping_cost"] == {"cost": "25.00", "since": "2026-12-12T00:00:00Z"}

    shirt, mug = body["products"]
    assert (shirt["title"], shirt["profit"]) == ("Shirt", "60.00")  # 150.00 − 90: unchanged
    # Shirt: 150.00 − 90 − 50.00 + 30.00 − fees (3.00 + 1.20); shipping not known for
    # order 3, so the shirt's shipping is left out entirely (not just order 3's part).
    assert shirt["contribution"] == {
        "returns": "50.00",
        "returned_units": 1,
        "restocked_cost": "30.00",
        "shipping": None,
        "payment_fees": "4.20",
        "amount": "35.80",
        "margin": "23.9",  # 35.80 / 150.00 = 23.87%
        "missing": ["shipping_cost"],
    }
    # Mug: 100.00 − 40 − 50.00 + 0 + shipping (1.81 + 5.00); fees of order 2 not known.
    assert (mug["title"], mug["profit"]) == ("Mug", "60.00")
    assert mug["contribution"] == {
        "returns": "50.00",
        "returned_units": 1,
        "restocked_cost": "0.00",
        "shipping": "6.81",
        "payment_fees": None,
        "amount": "16.81",
        "margin": "16.8",
        "missing": ["payment_fees"],
    }
    # All: 250.00 − 130 − 100.00 + 30.00, shipping and fees both left out.
    assert body["totals"]["contribution"] == {
        "returns": "100.00",
        "returned_units": 2,
        "restocked_cost": "30.00",
        "shipping": None,
        "payment_fees": None,
        "amount": "50.00",
        "margin": "20.0",
        "missing": ["payment_fees", "shipping_cost"],
        "orders": 3,
        "orders_without_fees": 1,  # order 2
        "orders_without_shipping": 1,  # order 3
    }


def test_a_return_with_unknown_restock_has_no_contribution(clients, margin_data, test_db):
    # A return synced before M-2.4: was the shirt back in stock? Not known.
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.refund_lines SET restocked = NULL WHERE order_line_id = %s"
            " AND store_id = %s",
            (margin_data.shirt_line, margin_data.store_a),
        )
    body = clients(margin_data.alice).get(f"/stores/{margin_data.store_a}/profit?days=7").json()
    shirt = body["products"][0]["contribution"]
    assert (shirt["amount"], shirt["restocked_cost"], shirt["margin"]) == (None, None, None)
    assert shirt["missing"] == ["restock", "shipping_cost"]
    assert body["products"][0]["profit"] == "60.00"  # the simple profit does not change
    totals = body["totals"]["contribution"]
    assert totals["amount"] is None  # never a partial total
    assert totals["missing"] == ["payment_fees", "restock", "shipping_cost"]


def test_another_stores_delivery_cost_is_never_used(clients, margin_data):
    body = clients(margin_data.bob).get(f"/stores/{margin_data.store_b}/profit?days=7").json()
    assert body["shipping_cost"] == {"cost": "999.00", "since": None}
    assert body["products"] == []  # store A's orders are not store B's


def test_refunded_money_no_line_explains_means_no_contribution(clients, margin_data, test_db):
    # Order 2 refunded 80.00, but its returned mug explains only 59.00: 21.00 went back
    # some way we don't read (e.g. an order adjustment). The mug's contribution is not known.
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.orders SET total_refunded = 80 WHERE id = %s", (margin_data.second,)
        )
    body = clients(margin_data.alice).get(f"/stores/{margin_data.store_a}/profit?days=7").json()
    mug = body["products"][1]["contribution"]
    assert mug["amount"] is None and mug["missing"] == ["payment_fees", "refunds"]
    assert body["totals"]["contribution"]["amount"] is None
