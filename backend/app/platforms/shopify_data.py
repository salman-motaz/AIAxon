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
    Change,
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

# An order's payments come as a plain list (not pages), so there is no hasNextPage to
# check: an order with this many payments may have more, so its fees are "not known".
# Kept small: each order page asks for orders × payments × fees, which costs query points.
MAX_TRANSACTIONS = 20

SHOP_QUERY = "{ shop { name currencyCode ianaTimezone taxesIncluded } }"

# The fields we read of each object, shared by the list and the single-object queries.
PRODUCT_FIELDS = "id title productType vendor status tags createdAt updatedAt"

VARIANT_FIELDS = """
  id title sku price compareAtPrice
  product { id }
  inventoryItem {
    id tracked
    unitCost { amount }
    inventoryLevels(first: 20) {
      pageInfo { hasNextPage }
      nodes {
        location { id name }
        quantities(names: ["available", "on_hand"]) { name quantity }
      }
    }
  }"""

ORDER_FIELDS = f"""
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
        restockType
      }}
    }}
    refundShippingLines(first: 10) {{
      pageInfo {{ hasNextPage }}
      nodes {{ subtotalAmountSet {MONEY} taxAmountSet {MONEY} }}
    }}
  }}
  transactions(first: {MAX_TRANSACTIONS}) {{
    kind status gateway
    fees {{ amount {{ amount currencyCode }} }}
  }}"""

PRODUCTS_QUERY = f"""
query Products($after: String) {{
  products(first: 100, after: $after) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{ {PRODUCT_FIELDS} }}
  }}
}}"""

VARIANTS_QUERY = f"""
query Variants($after: String) {{
  productVariants(first: 100, after: $after) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{ {VARIANT_FIELDS} }}
  }}
}}"""

ORDERS_QUERY = f"""
query Orders($after: String, $search: String, $sort: OrderSortKeys) {{
  orders(first: 25, after: $after, query: $search, sortKey: $sort) {{
    pageInfo {{ hasNextPage endCursor }}
    nodes {{ {ORDER_FIELDS} }}
  }}
}}"""

# One object, after a webhook said it changed. null = it no longer exists.
ORDER_QUERY = f"query Order($id: ID!) {{ order(id: $id) {{ {ORDER_FIELDS} }} }}"

PRODUCT_QUERY = f"""
query Product($id: ID!) {{
  product(id: $id) {{
    {PRODUCT_FIELDS}
    variants(first: 100) {{
      pageInfo {{ hasNextPage }}
      nodes {{ {VARIANT_FIELDS} }}
    }}
  }}
}}"""

STOCK_QUERY = f"""
query Stock($id: ID!) {{
  inventoryItem(id: $id) {{ variant {{ {VARIANT_FIELDS} }} }}
}}"""

WEBHOOKS_QUERY = """
query Webhooks($after: String) {
  webhookSubscriptions(first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { id topic uri }
  }
}"""

WEBHOOK_CREATE = """
mutation Subscribe($topic: WebhookSubscriptionTopic!, $sub: WebhookSubscriptionInput!) {
  webhookSubscriptionCreate(topic: $topic, webhookSubscription: $sub) {
    webhookSubscription { id }
    userErrors { field message }
  }
}"""

# What we subscribe to, and the only fields we want in each webhook. Ids are enough:
# the worker reads the object again with the queries above. Asking for nothing else
# keeps customer data (names, emails, addresses in orders) out of our system.
WEBHOOK_TOPICS = {
    "ORDERS_CREATE": ["id", "admin_graphql_api_id", "updated_at"],
    "ORDERS_UPDATED": ["id", "admin_graphql_api_id", "updated_at"],  # also refunds, cancels
    "PRODUCTS_CREATE": ["id", "admin_graphql_api_id", "updated_at"],
    "PRODUCTS_UPDATE": ["id", "admin_graphql_api_id", "updated_at"],
    "PRODUCTS_DELETE": ["id"],
    "INVENTORY_LEVELS_UPDATE": ["inventory_item_id", "location_id", "available", "updated_at"],
    "APP_UNINSTALLED": ["id"],
}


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
    # Shopify keeps the purchase cost on the inventory item ("Cost per item"); null if empty.
    unit_cost = node["inventoryItem"].get("unitCost")
    return VariantData(
        platform_id=node["id"],
        product_platform_id=node["product"]["id"],
        title=node["title"],
        sku=node.get("sku") or None,
        price=Decimal(node["price"]),
        compare_at_price=Decimal(compare_at) if compare_at else None,
        tracked=node["inventoryItem"]["tracked"],
        stock=tuple(stock),
        cost=Decimal(unit_cost["amount"]) if unit_cost else None,
    )


# Shopify's restockType of a returned unit -> did it go back to stock?
#   RETURN: returned to a location; CANCEL: the order was cancelled before the unit
#   left; LEGACY_RESTOCK: Shopify's old "restocked" -> all back in stock, sellable again.
#   NO_RESTOCK: refunded but the unit did not come back (damaged, kept by the customer).
#   Anything else (missing, or a value Shopify adds later): not known.
RESTOCKED = {"RETURN": True, "CANCEL": True, "LEGACY_RESTOCK": True, "NO_RESTOCK": False}

# Transactions that move money. An AUTHORIZATION only holds money; VOID cancels a hold.
MONEY_KINDS = {"SALE", "CAPTURE", "REFUND"}
PAID_KINDS = {"SALE", "CAPTURE"}  # the ones whose fees we count
SHOPIFY_PAYMENTS = "shopify_payments"  # the only gateway that reports its fees to the API


def payment_fees(transactions: list[dict], currency: str) -> Decimal | None:
    """What the payment provider kept from one order, or None if it is not known.

    Shopify fills `fees` only for Shopify Payments. So the fees are known only when
    every successful money transaction (SALE / CAPTURE / REFUND) went through Shopify
    Payments; then they are the sum of the fees of the successful SALE / CAPTURE ones.
    Not known (None, never 0):
    - no successful money transaction, or one by another provider (cash, PayPal...);
    - a successful payment with an empty fee list (we can't tell "0" from "not sent");
    - a fee in another currency than the order's (we never convert);
    - as many payments as we read (MAX_TRANSACTIONS): there may be more.
    Fees on REFUND transactions are not counted: whether Shopify gives a fee back on a
    refund is not verified, and Shopify Payments normally keeps it.
    """
    if len(transactions) >= MAX_TRANSACTIONS:
        return None
    done = [t for t in transactions if t["status"] == "SUCCESS" and t["kind"] in MONEY_KINDS]
    if not done or any(t["gateway"] != SHOPIFY_PAYMENTS for t in done):
        return None
    paid = [t for t in done if t["kind"] in PAID_KINDS]
    if not paid or any(not t["fees"] for t in paid):
        return None
    fees = [fee["amount"] for t in paid for fee in t["fees"]]
    if any(fee["currencyCode"] != currency for fee in fees):
        return None
    return sum((Decimal(fee["amount"]) for fee in fees), Decimal("0"))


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
    # A line never gives back more units than it sold: extra units in the refunds would
    # make net units negative and give back a purchase cost that was never spent. The
    # money of a refund is kept as it is (it really left the store).
    units_left = {line.platform_id: line.quantity for line in lines}
    # Shipping given back (VAT inside: subtotal + tax). Shopify's subtotal may already
    # be without VAT; we only use this to know IF shipping was refunded and to check
    # that the refunds add up, never as an exact amount on the screen.
    shipping_refunded = Decimal("0")
    for refund in node["refunds"]:
        ensure_complete(refund["refundLineItems"], f"returns of order {node['name']}")
        shipping_lines = refund["refundShippingLines"]
        ensure_complete(shipping_lines, f"refunded shipping of order {node['name']}")
        for item in shipping_lines["nodes"]:
            shipping_refunded += money(item["subtotalAmountSet"]) + money(item["taxAmountSet"])
        for item in refund["refundLineItems"]["nodes"]:
            line_id = item["lineItem"]["id"]
            quantity = max(0, min(item["quantity"], units_left.get(line_id, item["quantity"])))
            units_left[line_id] = units_left.get(line_id, quantity) - quantity
            refund_lines.append(
                RefundLineData(
                    platform_id=item["id"],
                    refund_platform_id=refund["id"],
                    line_platform_id=line_id,
                    refunded_at=when(refund["createdAt"]),
                    quantity=quantity,
                    subtotal=money(item["subtotalSet"]),
                    tax=money(item["totalTaxSet"]),
                    restocked=RESTOCKED.get(item.get("restockType")),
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
        shipping_lines=len(node["shippingLines"]["nodes"]),
        payment_fees=payment_fees(node["transactions"], node["currencyCode"]),
        shipping_refunded=shipping_refunded,
    )


def search_since(since: datetime, field: str = "processed_at") -> str:
    """Shopify search syntax: processed_at (sale date) or updated_at (last change) >= since."""
    return f"{field}:>='{since.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}'"


def webhook_change(topic: str, payload: dict) -> Change | None:
    """What a webhook tells us changed, in platform-neutral terms. None = not ours."""
    if topic.startswith("orders/"):
        return Change("order", payload["admin_graphql_api_id"])
    if topic.startswith("products/"):
        return Change("product", f"gid://shopify/Product/{payload['id']}")
    if topic == "inventory_levels/update":
        return Change("stock", f"gid://shopify/InventoryItem/{payload['inventory_item_id']}")
    if topic == "app/uninstalled":
        return Change("uninstalled", None)
    return None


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
        self,
        store_id: str,
        token: TokenProvider,
        query: str,
        variables: dict | None = None,
        retry_server_errors: bool = True,
    ) -> dict[str, Any]:
        """Run one GraphQL query, waiting and retrying when Shopify asks us to slow down.

        retry_server_errors=False for mutations (app/platforms/shopify_write.py): a 5xx
        answer may come after Shopify already applied the change, so sending it again
        could make a second product. 429 / THROTTLED are still retried: Shopify refused
        those before doing anything.
        """
        url = f"https://{store_id}/admin/api/{API_VERSION}/graphql.json"
        for attempt in range(MAX_RETRIES):
            headers = {"X-Shopify-Access-Token": await token()}
            async with httpx2.AsyncClient(transport=self._transport, timeout=60) as client:
                response = await client.post(
                    url, headers=headers, json={"query": query, "variables": variables or {}}
                )
            if response.status_code >= 500 and not retry_server_errors:
                raise PlatformDataError(f"Shopify answered {response.status_code} to a change")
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
        self, store_id: str, token: TokenProvider, since: datetime, changed: bool = False
    ) -> AsyncIterator[tuple[RawRecord, OrderData]]:
        """Orders sold since `since`, or (changed=True) changed since `since`, oldest first."""
        field, sort = ("updated_at", "UPDATED_AT") if changed else ("processed_at", "PROCESSED_AT")
        variables = {"search": search_since(since, field), "sort": sort}
        async for node in self.pages(store_id, token, ORDERS_QUERY, "orders", variables):
            yield RawRecord("order", node["id"], node), parse_order(node)

    async def order(
        self, store_id: str, token: TokenProvider, order_id: str
    ) -> tuple[RawRecord, OrderData] | None:
        node = (await self.query(store_id, token, ORDER_QUERY, {"id": order_id}))["order"]
        return (RawRecord("order", node["id"], node), parse_order(node)) if node else None

    async def product(
        self, store_id: str, token: TokenProvider, product_id: str
    ) -> tuple[RawRecord, ProductData, list[tuple[RawRecord, VariantData]]] | None:
        node = (await self.query(store_id, token, PRODUCT_QUERY, {"id": product_id}))["product"]
        if node is None:
            return None  # deleted
        ensure_complete(node["variants"], f"variants of product {node['id']}")
        variants = [
            (RawRecord("variant", v["id"], v), parse_variant(v)) for v in node["variants"]["nodes"]
        ]
        product_node = {k: v for k, v in node.items() if k != "variants"}
        return RawRecord("product", node["id"], product_node), parse_product(node), variants

    async def stock(
        self, store_id: str, token: TokenProvider, inventory_item_id: str
    ) -> tuple[RawRecord, VariantData] | None:
        data = await self.query(store_id, token, STOCK_QUERY, {"id": inventory_item_id})
        variant = (data["inventoryItem"] or {}).get("variant")
        return (
            (RawRecord("variant", variant["id"], variant), parse_variant(variant))
            if variant
            else None
        )

    async def ensure_webhooks(self, store_id: str, token: TokenProvider, uri: str) -> list[str]:
        """Subscribe to every topic in WEBHOOK_TOPICS at `uri`, once. Returns those added."""
        existing = {
            (node["topic"], node["uri"])
            async for node in self.pages(store_id, token, WEBHOOKS_QUERY, "webhookSubscriptions")
        }
        added = []
        for topic, fields in WEBHOOK_TOPICS.items():
            if (topic, uri) in existing:
                continue
            sub = {"uri": uri, "format": "JSON", "includeFields": fields}
            data = await self.query(store_id, token, WEBHOOK_CREATE, {"topic": topic, "sub": sub})
            errors = data["webhookSubscriptionCreate"]["userErrors"]
            if errors:
                raise PlatformDataError(f"webhook {topic}: {errors[0]['message']}")
            added.append(topic)
        return added
