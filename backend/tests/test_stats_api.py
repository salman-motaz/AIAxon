"""The statistics screen API (M-1.3): GET /stores/{store_id}/stats.

Real database (aiaxon_test). Alice is a member of store A, Bob of store B
(`two_stores` in conftest.py); both stores are in Asia/Jerusalem (UTC+2 in
December) and sell in ILS. Rows are inserted with the owner connection, the
clock is set to NOW, and every expected number was calculated by hand.
"""

from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.stats.routes import get_now

# 12:00 in Jerusalem. "Last 7 days" = 2026-12-09 .. 2026-12-15 (yesterday), so the
# period is [2026-12-08 22:00 UTC, 2026-12-15 22:00 UTC).
NOW = datetime(2026, 12, 16, 10, 0, tzinfo=UTC)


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


def utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


class Rows:
    """Inserts store rows with the owner connection (no store session needed)."""

    def __init__(self, conn, store_id):
        self.conn, self.store_id = conn, store_id

    def product(self, title, status="ACTIVE", deleted=False, platform_id=None):
        return self.conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status, deleted_at)"
            " VALUES (%s, %s, %s, %s, %s) RETURNING id",
            (
                self.store_id,
                platform_id or f"p-{uuid4()}",
                title,
                status,
                NOW if deleted else None,
            ),
        ).fetchone()[0]

    def variant(self, product_id, tracked=True, stock=()):
        variant_id = self.conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, %s, 'Default', 0, %s) RETURNING id",
            (self.store_id, product_id, f"v-{uuid4()}", tracked),
        ).fetchone()[0]
        for number, available in enumerate(stock):  # one stock row per location
            self.conn.execute(
                "INSERT INTO core.stock_levels"
                " (store_id, variant_id, location_platform_id, location_name, available)"
                " VALUES (%s, %s, %s, 'Shop', %s)",
                (self.store_id, variant_id, f"loc-{number}", available),
            )
        return variant_id

    def order(self, processed_at, shipping="0", shipping_tax="0", is_test=False):
        # Only the columns this screen reads matter; the rest are filled with zeros.
        return self.conn.execute(
            "INSERT INTO core.orders (store_id, platform_id, name, processed_at,"
            " platform_created_at, platform_updated_at, currency, taxes_included, is_test,"
            " subtotal, total_discounts, shipping, shipping_tax, total_tax, total_price,"
            " total_refunded)"
            " VALUES (%s, %s, '#1', %s, %s, %s, 'ILS', true, %s, 0, 0, %s, %s, 0, 0, 0)"
            " RETURNING id",
            (
                self.store_id,
                f"o-{uuid4()}",
                utc(processed_at),
                utc(processed_at),
                utc(processed_at),
                is_test,
                shipping,
                shipping_tax,
            ),
        ).fetchone()[0]

    def line(self, order_id, variant_id, quantity, unit_price, discount, tax, **extra):
        return self.conn.execute(
            "INSERT INTO core.order_lines (store_id, order_id, platform_id, variant_id,"
            " product_platform_id, title, quantity, unit_price, discount, tax)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                self.store_id,
                order_id,
                f"l-{uuid4()}",
                variant_id,
                extra.get("product_platform_id"),
                extra.get("title", "line title"),
                quantity,
                unit_price,
                discount,
                tax,
            ),
        ).fetchone()[0]

    def refund(self, order_id, order_line_id, refunded_at, quantity, subtotal, tax):
        self.conn.execute(
            "INSERT INTO core.refund_lines (store_id, order_id, order_line_id, platform_id,"
            " refund_platform_id, refunded_at, quantity, subtotal, tax)"
            " VALUES (%s, %s, %s, %s, 'r', %s, %s, %s, %s)",
            (
                self.store_id,
                order_id,
                order_line_id,
                f"rl-{uuid4()}",
                utc(refunded_at),
                quantity,
                subtotal,
                tax,
            ),
        )

    def sync(self, kind, orders_since, finished_at):
        self.conn.execute(
            "INSERT INTO core.sync_runs (store_id, kind, status, orders_since, finished_at)"
            " VALUES (%s, %s, 'done', %s, %s)",
            (self.store_id, kind, orders_since and utc(orders_since), utc(finished_at)),
        )


@pytest.fixture
def store_data(test_db, two_stores):
    """Store A: a year of history, sales inside and around the period. Store B: one sale."""
    with psycopg.connect(test_db.admin) as conn:
        a = Rows(conn, two_stores.store_a)
        # History from 2025-12-15 22:30 UTC = 2025-12-16 00:30 in Jerusalem.
        a.sync("history", "2025-12-15 22:30", "2026-12-16 08:00")
        a.sync("catchup", None, "2026-12-16 09:00")  # the latest finished sync

        umbrella = a.product("Umbrella")
        umbrella_v = a.variant(umbrella, stock=(3, 4))  # two locations: 7 available
        charger = a.product("Charger", status="DRAFT")
        charger_v = a.variant(charger, stock=(0,))  # out of stock
        a.variant(a.product("Gone", deleted=True), stock=(9,))  # deleted: not in stock

        # 23:30 in Jerusalem on 2026-12-15, the last day: counts.
        # 2 × 100.00 − 20.00 = 180.00, VAT inside 27.46. Shipping 30.00, VAT inside 4.58.
        o1 = a.order("2026-12-15 21:30", shipping="30.00", shipping_tax="4.58")
        a.line(o1, umbrella_v, 2, "100.00", "20.00", "27.46")
        # 00:10 in Jerusalem on 2026-12-16, today: not counted.
        a.line(a.order("2026-12-15 22:10"), umbrella_v, 1, "100.00", "0", "15.25")
        # A test order inside the period: not counted.
        a.line(a.order("2026-12-12 10:00", is_test=True), umbrella_v, 5, "100.00", "0", "76.27")
        # 23:50 in Jerusalem on 2026-12-08, the day before the period: not counted ...
        o4 = a.order("2026-12-08 21:50")
        charger_line = a.line(o4, charger_v, 1, "59.00", "0", "9.00")
        # ... but its return on 2026-12-12 counts, on its own day: 59.00, VAT inside 9.00.
        a.refund(o4, charger_line, "2026-12-12 10:00", 1, "59.00", "9.00")
        # A deleted variant: grouped by the platform's product id, titled from the line.
        o5 = a.order("2026-12-10 10:00")
        a.line(
            o5,
            None,
            1,
            "23.60",
            "0",
            "3.60",
            product_platform_id="gid://shopify/Product/9",
            title="Old hat",
        )
        # Money given back with no order line (e.g. a goodwill refund): totals only.
        # 11.80, VAT inside 1.80.
        a.refund(o1, None, "2026-12-14 10:00", 1, "11.80", "1.80")

        b = Rows(conn, two_stores.store_b)
        b_v = b.variant(b.product("B secret"), stock=(1,))
        b.line(b.order("2026-12-14 10:00"), b_v, 1, "118.00", "0", "18.00")
    two_stores.umbrella, two_stores.charger = str(umbrella), str(charger)
    return two_stores


def test_member_gets_the_stats_of_the_last_7_days(clients, store_data):
    response = clients(store_data.alice).get(f"/stores/{store_data.store_a}/stats?days=7")
    assert response.status_code == 200
    body = response.json()

    assert (body["currency"], body["timezone"]) == ("ILS", "Asia/Jerusalem")
    assert (body["from"], body["to"]) == ("2026-12-09", "2026-12-15")
    assert body["history_from"] == "2025-12-16"  # local date of the history's start
    assert body["complete"] is True  # the period starts long after the history
    assert body["synced_at"] == "2026-12-16T09:00:00Z"

    assert body["sales"] == {
        "orders": 2,  # o1 and o5
        "units_sold": 3,  # 2 umbrellas + 1 old hat
        "units_returned": 2,  # the charger + the refund with no line
        # Umbrella: paid 180.00 − 27.46 = 152.54; 200.00 × 152.54 / 180.00 -> 169.49.
        # Old hat: 23.60 − 3.60 = 20.00.
        "gross_sales": "189.49",
        "discounts": "16.95",  # 169.49 − 152.54
        "returns": "60.00",  # 59.00 − 9.00 = 50.00, plus 11.80 − 1.80 = 10.00
        "net_sales": "112.54",  # 189.49 − 16.95 − 60.00
        "shipping": "25.42",  # 30.00 − 4.58
        "taxes": "24.84",  # 27.46 + 4.58 + 3.60 − 9.00 − 1.80
        # 112.54 + 25.42 + 24.84; also what customers paid minus what they got back:
        # 210.00 + 23.60 − 59.00 − 11.80.
        "total_sales": "162.80",
    }

    assert body["sold_products"] == [
        {
            "product_id": store_data.umbrella,
            "title": "Umbrella",
            "deleted": False,
            "units_sold": 2,
            "units_returned": 0,
            "net_units": 2,
            "gross_sales": "169.49",
            "discounts": "16.95",
            "returns": "0.00",
            "net_sales": "152.54",
        },
        {
            "product_id": None,  # the variant was deleted and no product has its platform id
            "title": "Old hat",
            "deleted": True,
            "units_sold": 1,
            "units_returned": 0,
            "net_units": 1,
            "gross_sales": "20.00",
            "discounts": "0.00",
            "returns": "0.00",
            "net_sales": "20.00",
        },
        {
            "product_id": store_data.charger,
            "title": "Charger",  # sold before the period, returned inside it
            "deleted": False,
            "units_sold": 0,
            "units_returned": 1,
            "net_units": -1,
            "gross_sales": "0.00",
            "discounts": "0.00",
            "returns": "50.00",
            "net_sales": "-50.00",
        },
    ]

    # "Gone" is deleted, so it is not counted; Charger is a draft and out of stock.
    assert body["products"] == {
        "total": 2,
        "active": 1,
        "draft": 1,
        "archived": 0,
        "out_of_stock": 1,
    }
    assert [
        (r["title"], r["status"], r["available"], r["out_of_stock_variants"]) for r in body["stock"]
    ] == [
        ("Charger", "DRAFT", 0, 1),
        ("Umbrella", "ACTIVE", 7, 0),  # 3 + 4 over two locations
    ]


def test_default_period_is_30_days(clients, store_data):
    body = clients(store_data.alice).get(f"/stores/{store_data.store_a}/stats").json()
    assert (body["from"], body["to"]) == ("2026-11-16", "2026-12-15")
    assert body["complete"] is True


def test_period_starting_on_the_first_history_day_is_not_complete(clients, store_data):
    # 365 days: from 2025-12-16 00:00 Jerusalem = 2025-12-15 22:00 UTC. The history
    # starts at 22:30 UTC that evening, so the first half hour was never copied:
    # same date, but not complete.
    body = clients(store_data.alice).get(f"/stores/{store_data.store_a}/stats?days=365").json()
    assert (body["from"], body["history_from"]) == ("2025-12-16", "2025-12-16")
    assert body["complete"] is False


def test_line_without_variant_joins_its_live_product(clients, test_db, two_stores):
    # A variant was deleted, but the product is still in the store: its lines must be
    # in the same row as the lines sold through a live variant, not in a second row.
    with psycopg.connect(test_db.admin) as conn:
        a = Rows(conn, two_stores.store_a)
        scarf = a.product("Scarf", platform_id="gid://shopify/Product/5")
        scarf_v = a.variant(scarf)
        order = a.order("2026-12-12 10:00")
        # 1 × 59.00, VAT inside 9.00 -> 50.00.
        a.line(order, scarf_v, 1, "59.00", "0", "9.00")
        # 2 × 59.00 − 11.80, VAT inside 16.20: paid 106.20 -> 90.00 without VAT;
        # gross 118.00 × 90.00 / 106.20 = 100.00, discount 10.00.
        a.line(
            order,
            None,
            2,
            "59.00",
            "11.80",
            "16.20",
            product_platform_id="gid://shopify/Product/5",
            title="Scarf (red)",
        )
    body = clients(two_stores.alice).get(f"/stores/{two_stores.store_a}/stats?days=7").json()
    assert body["sold_products"] == [
        {
            "product_id": str(scarf),
            "title": "Scarf",  # the product's title, not the line's
            "deleted": False,
            "units_sold": 3,
            "units_returned": 0,
            "net_units": 3,
            "gross_sales": "150.00",  # 50.00 + 100.00
            "discounts": "10.00",
            "returns": "0.00",
            "net_sales": "140.00",
        }
    ]


def test_sold_product_deleted_from_the_store_is_marked(clients, test_db, two_stores):
    # The product is gone from the store (deleted_at set) but we still know it:
    # product_id stays its uuid, and "deleted" says it is gone.
    with psycopg.connect(test_db.admin) as conn:
        a = Rows(conn, two_stores.store_a)
        gone = a.product("Gone", deleted=True)
        gone_v = a.variant(gone)
        # 1 × 23.60, VAT inside 3.60 -> 20.00.
        a.line(a.order("2026-12-12 10:00"), gone_v, 1, "23.60", "0", "3.60")
    body = clients(two_stores.alice).get(f"/stores/{two_stores.store_a}/stats?days=7").json()
    (row,) = body["sold_products"]
    assert (row["product_id"], row["title"], row["deleted"]) == (str(gone), "Gone", True)
    assert (row["units_sold"], row["net_sales"]) == (1, "20.00")
    assert body["stock"] == []  # a deleted product is not in the stock list


def test_only_7_30_90_or_365_days(clients, store_data):
    response = clients(store_data.alice).get(f"/stores/{store_data.store_a}/stats?days=10")
    assert response.status_code == 422


def test_non_member_gets_404(clients, store_data):
    response = clients(store_data.bob).get(f"/stores/{store_data.store_a}/stats")
    assert response.status_code == 404
    assert response.json() == {"detail": "store_not_found"}


def test_one_store_never_sees_another_stores_sales(clients, store_data):
    alice = clients(store_data.alice).get(f"/stores/{store_data.store_a}/stats").json()
    titles = {r["title"] for r in alice["sold_products"]} | {r["title"] for r in alice["stock"]}
    assert "B secret" not in titles

    bob = clients(store_data.bob).get(f"/stores/{store_data.store_b}/stats").json()
    assert [r["title"] for r in bob["sold_products"]] == ["B secret"]
    assert [r["title"] for r in bob["stock"]] == ["B secret"]
    assert bob["sales"]["orders"] == 1
    assert bob["sales"]["total_sales"] == "118.00"


def test_no_finished_sync_yet(clients, two_stores):
    body = clients(two_stores.alice).get(f"/stores/{two_stores.store_a}/stats").json()
    assert (body["history_from"], body["synced_at"]) == (None, None)
    assert body["complete"] is False
    assert body["sales"]["orders"] == 0
    assert body["sales"]["total_sales"] == "0.00"
    assert (body["sold_products"], body["stock"]) == ([], [])
    assert body["products"]["total"] == 0
