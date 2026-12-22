"""Reading store data from Shopify (S-1.3): parsing, paging, rate limit, errors.
No network: Shopify is faked with httpx2.MockTransport."""

from datetime import UTC, datetime
from decimal import Decimal

import httpx2
import pytest

from app.platforms.base import PlatformDataError
from app.platforms.shopify_data import (
    ORDERS_QUERY,
    PRODUCTS_QUERY,
    VARIANTS_QUERY,
    ShopifyReader,
    parse_order,
    parse_variant,
    search_since,
)
from tests import shopify_fixtures as fx

STORE = "aiaxon-dev.myshopify.com"
TOKEN = "shpat_TOP_SECRET"


async def token():
    return TOKEN


def test_order_amounts_are_exact_decimals():
    node = fx.order(
        1002,
        "2025-12-14T06:48:00Z",
        [fx.line(1, 10, "149.0", 1, "22.73"), fx.line(2, 11, "39.9", 1, "6.09")],
        total="218.9",
        tax="38.21",
        shipping="30.0",
        shipping_tax="4.58",
        refunds=[fx.refund(7, 2, 1, "39.9", "6.09", "2026-01-05T09:00:00Z")],
        refunded="39.9",
    )
    order = parse_order(node)
    assert order.total_price == Decimal("218.9") and isinstance(order.total_price, Decimal)
    assert order.processed_at == datetime(2025, 12, 14, 6, 48, tzinfo=UTC)
    assert order.shipping_tax == Decimal("4.58")
    assert [(li.quantity, li.unit_price, li.tax) for li in order.lines] == [
        (1, Decimal("149.0"), Decimal("22.73")),
        (1, Decimal("39.9"), Decimal("6.09")),
    ]
    (returned,) = order.refund_lines
    assert returned.line_platform_id == "gid://shopify/LineItem/2"
    assert (returned.subtotal, returned.tax) == (Decimal("39.9"), Decimal("6.09"))


def test_a_line_of_a_deleted_product_is_kept_without_variant():
    node = fx.order(
        1, "2026-01-01T10:00:00Z", [fx.line(1, None, "10.0", 1, "1.53")], "10.0", "1.53"
    )
    (line,) = parse_order(node).lines
    assert line.variant_platform_id is None and line.unit_price == Decimal("10.0")


def test_variant_with_stock_in_two_locations():
    node = fx.variant(5, 1, price="59.90", stock={"gid://shopify/Location/1": 7, "loc/2": 3})
    variant = parse_variant(node)
    assert variant.price == Decimal("59.90")
    assert [(s.location_platform_id, s.available) for s in variant.stock] == [
        ("gid://shopify/Location/1", 7),
        ("loc/2", 3),
    ]


def test_variant_purchase_cost_from_the_store_is_an_exact_decimal():
    variant = parse_variant(fx.variant(5, 1, cost="12.35"))
    assert variant.cost == Decimal("12.35") and isinstance(variant.cost, Decimal)


def test_an_empty_cost_field_is_no_cost_not_zero():
    assert parse_variant(fx.variant(5, 1, cost=None)).cost is None


def test_the_cost_field_is_requested():
    assert "unitCost { amount }" in VARIANTS_QUERY


def test_an_incomplete_nested_list_stops_loudly():
    node = fx.order(1, "2026-01-01T10:00:00Z", [fx.line(1, 10, "10.0", 1, "1.53")], "10", "1.53")
    node["lineItems"]["pageInfo"]["hasNextPage"] = True  # an order with more lines than we read
    with pytest.raises(PlatformDataError, match="lines of order #1"):
        parse_order(node)


def test_no_customer_personal_data_is_requested():
    for query in (ORDERS_QUERY, PRODUCTS_QUERY, VARIANTS_QUERY):
        for field in ("customer", "email", "phone", "address", "billing", "shippingAddress"):
            assert field not in query


def test_orders_are_searched_by_sale_date():
    since = datetime(2025, 12, 13, 12, 0, tzinfo=UTC)
    assert search_since(since) == "processed_at:>='2025-12-13T12:00:00Z'"


async def collect(iterator):
    return [item async for item in iterator]


@pytest.mark.anyio
async def test_reads_every_page_and_sends_the_token_only_in_the_header():
    orders = [fx.order(n, "2026-01-01T10:00:00Z", [], "0.0", "0.0") for n in range(1, 6)]
    shopify = fx.FakeShopify([], [], orders)
    reader = ShopifyReader(httpx2.MockTransport(shopify.handler))

    result = await collect(reader.orders(STORE, token, datetime(2025, 12, 13, tzinfo=UTC)))

    assert [o.name for _, o in result] == ["#1", "#2", "#3", "#4", "#5"]
    assert len(shopify.requests) == 3  # 2 + 2 + 1 per page
    assert set(shopify.tokens) == {TOKEN}
    assert all(TOKEN not in str(body) for body in shopify.requests)
    raw, _ = result[0]
    assert raw.kind == "order" and raw.payload["id"] == "gid://shopify/Order/1"


@pytest.mark.anyio
async def test_waits_and_retries_when_shopify_says_slow_down():
    answers = iter(
        [
            httpx2.Response(
                200,
                json={
                    "errors": [{"message": "Throttled", "extensions": {"code": "THROTTLED"}}],
                    "extensions": {
                        "cost": {
                            "throttleStatus": {
                                "maximumAvailable": 2000.0,
                                "currentlyAvailable": 100,
                                "restoreRate": 100.0,
                            }
                        }
                    },
                },
            ),
            httpx2.Response(429),
            httpx2.Response(200, json={"data": {"shop": fx.SHOP}}),
        ]
    )
    waits = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    reader = ShopifyReader(httpx2.MockTransport(lambda request: next(answers)), sleep=fake_sleep)
    shop = await reader.shop(STORE, token)

    assert shop.timezone == "Asia/Jerusalem"
    assert waits == [2.0, 4.0]  # (300 − 100) / 100 points per second, then the 429 back-off


@pytest.mark.anyio
async def test_a_refusal_is_an_error_without_the_token():
    reader = ShopifyReader(httpx2.MockTransport(lambda request: httpx2.Response(401, text=TOKEN)))
    with pytest.raises(PlatformDataError) as error:
        await reader.shop(STORE, token)
    assert "401" in str(error.value) and TOKEN not in str(error.value)
