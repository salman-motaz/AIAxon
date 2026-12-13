"""Reading store data from Shopify's Admin GraphQL API (read-only).

GraphQL: one URL; each request says exactly which fields it wants. Lists come
in pages: each answer has `pageInfo.endCursor`, sent back as `after` for the
next page.

Rate limit: Shopify gives each app a "bucket" of query points per store that
refills every second (`throttleStatus` in each answer). We wait when it runs
low instead of being refused.

No customer personal data is requested (intent §14): no customer, email,
address or phone fields, only what was sold, when and for how much.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx2

from app.platforms.base import (
    OrderData,
    OrderLineData,
    PlatformDataError,
    ProductData,
    RawRecord,
    RefundLineData,
    ShopData,
    StockData,
    TokenProvider,
    VariantData,
)

API_VERSION = "2026-10"  # Shopify releases a version every 3 months; each lives ~1 year
KEEP_AVAILABLE = 300  # wait for the bucket to refill above this many points
MAX_RETRIES = 5

MONEY = "{ shopMoney { amount } }"

SHOP_QUERY = "{ shop { name currencyCode ianaTimezone taxesIncluded } }"

PRODUCTS_QUERY = """
query Products($after: String) {
  products(first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { id title productType vendor status tags createdAt updatedAt }
  }
}"""

VARIANTS_QUERY = """
query Variants($after: String) {
  productVariants(first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes {
      id title sku price compareAtPrice
      product { id }
      inventoryItem {
        id tracked
        inventoryLevels(first: 20) {
          pageInfo { hasNextPage }
          nodes {
            location { id name }
            quantities(names: ["available", "on_hand"]) { name quantity }
          }
        }
      }
    }
  }
}"""

ORDERS_QUERY = f"""
query Orders($after: String, $search: String) {{
  orders(first: 25, after: $after, query: $search, sortKey: PROCESSED_AT) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      id name processedAt createdAt updatedAt cancelledAt
      currencyCode taxesIncluded test displayFinancialStatus
      subtotalPriceSet {MONEY} totalDiscountsSet {MONEY} totalShippingPriceSet {MONEY}
      totalTaxSet {MONEY} totalPriceSet {MONEY} totalRefundedSet {MONEY}
      shippingLines(first: 10) {{
        pageInfo {{ hasNextPage }}
        nodes {{ taxLines {{ priceSet {MONEY} }} }}
      }}
      lineItems(first: 100) {{
        pageInfo {{ hasNextPage }}
        nodes {{
          id title sku quantity
          variant {{ id }}
          product {{ id }}
          originalUnitPriceSet {MONEY}
          totalDiscountSet {MONEY}
          taxLines {{ rate priceSet {MONEY} }}
        }}
      }}
      refunds(first: 20) {{
        id createdAt
        refundLineItems(first: 100) {{
          pageInfo {{ hasNextPage }}
          nodes {{
            id quantity
            lineItem {{ id }}
            subtotalSet {MONEY}
            totalTaxSet {MONEY}
          }}
        }}
      }}
    }}
  }}
}}"""


# ---- Turning Shopify's answer into our shapes (pure functions, tested alone) ----


def money(value: dict | None) -> Decimal:
    """{"shopMoney": {"amount": "268.8"}} -> Decimal("268.8"). Never a float."""
    if not value:
        return Decimal("0")
    return Decimal(value["shopMoney"]["amount"])


def when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def ensure_complete(connection: dict, what: str) -> None:
    """We ask for big pages of nested lists. If one is still not complete, stop
    loudly: silently missing order lines would make every total wrong."""
    if connection["pageInfo"]["hasNextPage"]:
        raise PlatformDataError(f"{what}: more items than one request returns (not supported yet)")


def parse_shop(node: dict) -> ShopData:
    return ShopData(
        name=node["name"],
        currency=node["currencyCode"],
        timezone=node["ianaTimezone"],
        taxes_included=node["taxesIncluded"],
    )


def parse_product(node: dict) -> ProductData:
    return ProductData(
        platform_id=node["id"],
        title=node["title"],
        product_type=node["productType"],
        vendor=node["vendor"],
        status=node["status"],
        tags=tuple(node["tags"]),
        created_at=when(node["createdAt"]),
        updated_at=when(node["updatedAt"]),
    )


def parse_variant(node: dict) -> VariantData:
    levels = node["inventoryItem"]["inventoryLevels"]
    ensure_complete(levels, f"stock locations of variant {node['id']}")
    stock = []
    for level in levels["nodes"]:
        quantities = {q["name"]: q["quantity"] for q in level["quantities"]}
        stock.append(
            StockData(
                location_platform_id=level["location"]["id"],
                location_name=level["location"]["name"],
                available=quantities["available"],
                on_hand=quantities.get("on_hand"),
            )
        )
    compare_at = node.get("compareAtPrice")
    return VariantData(
        platform_id=node["id"],
        product_platform_id=node["product"]["id"],
        title=node["title"],
        sku=node.get("sku") or None,
        price=Decimal(node["price"]),
        compare_at_price=Decimal(compare_at) if compare_at else None,
        tracked=node["inventoryItem"]["tracked"],
        stock=tuple(stock),
    )


def parse_order(node: dict) -> OrderData:
    ensure_complete(node["lineItems"], f"lines of order {node['name']}")
    ensure_complete(node["shippingLines"], f"shipping lines of order {node['name']}")

    lines = tuple(
        OrderLineData(
            platform_id=line["id"],
            variant_platform_id=(line.get("variant") or {}).get("id"),
            product_platform_id=(line.get("product") or {}).get("id"),
            title=line["title"],
            sku=line.get("sku") or None,
            quantity=line["quantity"],
            unit_price=money(line["originalUnitPriceSet"]),
            discount=money(line["totalDiscountSet"]),
            tax=sum((money(tax["priceSet"]) for tax in line["taxLines"]), Decimal("0")),
        )
        for line in node["lineItems"]["nodes"]
    )

    refund_lines = []
    for refund in node["refunds"]:
        ensure_complete(refund["refundLineItems"], f"returns of order {node['name']}")
        for item in refund["refundLineItems"]["nodes"]:
            refund_lines.append(
                RefundLineData(
                    platform_id=item["id"],
                    refund_platform_id=refund["id"],
                    line_platform_id=item["lineItem"]["id"],
                    refunded_at=when(refund["createdAt"]),
                    quantity=item["quantity"],
                    subtotal=money(item["subtotalSet"]),
                    tax=money(item["totalTaxSet"]),
                )
            )

    shipping_tax = sum(
        (
            money(tax["priceSet"])
            for shipping in node["shippingLines"]["nodes"]
            for tax in shipping["taxLines"]
        ),
        Decimal("0"),
    )
    return OrderData(
        platform_id=node["id"],
        name=node["name"],
        processed_at=when(node["processedAt"]),
        created_at=when(node["createdAt"]),
        updated_at=when(node["updatedAt"]),
        cancelled_at=when(node.get("cancelledAt")),
        currency=node["currencyCode"],
        taxes_included=node["taxesIncluded"],
        is_test=node["test"],
        financial_status=node.get("displayFinancialStatus"),
        subtotal=money(node.get("subtotalPriceSet")),
        total_discounts=money(node.get("totalDiscountsSet")),
        shipping=money(node["totalShippingPriceSet"]),
        shipping_tax=shipping_tax,
        total_tax=money(node.get("totalTaxSet")),
        total_price=money(node["totalPriceSet"]),
        total_refunded=money(node["totalRefundedSet"]),
        lines=lines,
        refund_lines=tuple(refund_lines),
    )


def search_since(since: datetime) -> str:
    """Shopify search syntax: orders whose sale happened at or after `since`."""
    return f"processed_at:>='{since.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}'"


# ---- Talking to Shopify --------------------------------------------------------


class ShopifyReader:
    def __init__(
        self,
        transport: httpx2.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,  # tests skip the waiting
    ):
        self._transport = transport
        self._sleep = sleep

    async def query(
        self, store_id: str, token: TokenProvider, query: str, variables: dict | None = None
    ) -> dict[str, Any]:
        """Run one GraphQL query, waiting and retrying when Shopify asks us to slow down."""
        url = f"https://{store_id}/admin/api/{API_VERSION}/graphql.json"
        for attempt in range(MAX_RETRIES):
            headers = {"X-Shopify-Access-Token": await token()}
            async with httpx2.AsyncClient(transport=self._transport, timeout=60) as client:
                response = await client.post(
                    url, headers=headers, json={"query": query, "variables": variables or {}}
                )
            if response.status_code == 429 or response.status_code >= 500:
                await self._sleep(2.0 * (attempt + 1))  # busy or a passing error: wait, retry
                continue
            if response.status_code != 200:
                # e.g. 401 (token revoked) / 403 (scope missing). The token is never in the text.
                raise PlatformDataError(f"Shopify refused the request ({response.status_code})")

            body = response.json()
            throttle = body.get("extensions", {}).get("cost", {}).get("throttleStatus")
            errors = body.get("errors")
            if errors:
                if any(e.get("extensions", {}).get("code") == "THROTTLED" for e in errors):
                    await self._wait_for_points(throttle, needed=KEEP_AVAILABLE)
                    continue
                raise PlatformDataError(f"Shopify query error: {errors[0].get('message', '')}")
            await self._wait_for_points(throttle, needed=KEEP_AVAILABLE)
            return body["data"]
        raise PlatformDataError(f"Shopify still busy after {MAX_RETRIES} tries")

    async def _wait_for_points(self, throttle: dict | None, needed: float) -> None:
        if not throttle:
            return
        missing = needed - throttle["currentlyAvailable"]
        if missing > 0:
            await self._sleep(missing / throttle["restoreRate"])

    async def pages(
        self,
        store_id: str,
        token: TokenProvider,
        query: str,
        field: str,
        variables: dict | None = None,
    ) -> AsyncIterator[dict]:
        """Every node of a paged list, page after page."""
        after = None
        while True:
            data = await self.query(store_id, token, query, {**(variables or {}), "after": after})
            connection = data[field]
            for node in connection["nodes"]:
                yield node
            if not connection["pageInfo"]["hasNextPage"]:
                return
            after = connection["pageInfo"]["endCursor"]

    async def shop(self, store_id: str, token: TokenProvider) -> ShopData:
        return parse_shop((await self.query(store_id, token, SHOP_QUERY))["shop"])

    async def products(
        self, store_id: str, token: TokenProvider
    ) -> AsyncIterator[tuple[RawRecord, ProductData]]:
        async for node in self.pages(store_id, token, PRODUCTS_QUERY, "products"):
            yield RawRecord("product", node["id"], node), parse_product(node)

    async def variants(
        self, store_id: str, token: TokenProvider
    ) -> AsyncIterator[tuple[RawRecord, VariantData]]:
        async for node in self.pages(store_id, token, VARIANTS_QUERY, "productVariants"):
            yield RawRecord("variant", node["id"], node), parse_variant(node)

    async def orders(
        self, store_id: str, token: TokenProvider, since: datetime
    ) -> AsyncIterator[tuple[RawRecord, OrderData]]:
        variables = {"search": search_since(since)}
        async for node in self.pages(store_id, token, ORDERS_QUERY, "orders", variables):
            yield RawRecord("order", node["id"], node), parse_order(node)
