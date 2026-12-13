"""Shopify GraphQL answers for tests, shaped like the real ones from aiaxon-dev
(amounts come as strings such as "268.8", ids as gid://shopify/...)."""

import json

import httpx2

LOCATION = {"id": "gid://shopify/Location/1", "name": "Shop location"}


def money(amount: str) -> dict:
    return {"shopMoney": {"amount": amount}}


def page(nodes: list, has_next: bool = False, cursor: str | None = None) -> dict:
    return {"pageInfo": {"hasNextPage": has_next, "endCursor": cursor}, "nodes": nodes}


def product(n: int, title: str = "מטריה") -> dict:
    return {
        "id": f"gid://shopify/Product/{n}",
        "title": title,
        "productType": "Umbrellas",
        "vendor": "AIAxon Test Supplier",
        "status": "ACTIVE",
        "tags": ["season:winter"],
        "createdAt": "2025-11-01T10:00:00Z",
        "updatedAt": "2026-12-11T18:00:00Z",
    }


def variant(n: int, product_n: int, price: str = "59.90", stock: dict | None = None) -> dict:
    stock = {LOCATION["id"]: 120} if stock is None else stock
    return {
        "id": f"gid://shopify/ProductVariant/{n}",
        "title": "Default Title",
        "sku": None,
        "price": price,
        "compareAtPrice": None,
        "product": {"id": f"gid://shopify/Product/{product_n}"},
        "inventoryItem": {
            "id": f"gid://shopify/InventoryItem/{n}",
            "tracked": True,
            "inventoryLevels": page(
                [
                    {
                        "location": {"id": loc, "name": "Shop location"},
                        "quantities": [
                            {"name": "available", "quantity": qty},
                            {"name": "on_hand", "quantity": qty},
                        ],
                    }
                    for loc, qty in stock.items()
                ]
            ),
        },
    }


def line(n: int, variant_n: int | None, price: str, qty: int, tax: str, discount: str = "0.0"):
    return {
        "id": f"gid://shopify/LineItem/{n}",
        "title": "מטריה",
        "sku": None,
        "quantity": qty,
        "variant": {"id": f"gid://shopify/ProductVariant/{variant_n}"} if variant_n else None,
        "product": {"id": "gid://shopify/Product/1"} if variant_n else None,
        "originalUnitPriceSet": money(price),
        "totalDiscountSet": money(discount),
        "taxLines": [{"rate": 0.18, "priceSet": money(tax)}],
    }


def order(
    n: int,
    processed_at: str,
    lines: list,
    total: str,
    tax: str,
    shipping: str = "0.0",
    shipping_tax: str | None = None,
    refunds: list | None = None,
    refunded: str = "0.0",
    test: bool = False,
) -> dict:
    return {
        "id": f"gid://shopify/Order/{n}",
        "name": f"#{n}",
        "processedAt": processed_at,
        "createdAt": "2026-12-11T18:17:15Z",
        "updatedAt": "2026-12-11T18:17:15Z",
        "cancelledAt": None,
        "currencyCode": "ILS",
        "taxesIncluded": True,
        "test": test,
        "displayFinancialStatus": "PAID",
        "subtotalPriceSet": money(total),
        "totalDiscountsSet": money("0.0"),
        "totalShippingPriceSet": money(shipping),
        "totalTaxSet": money(tax),
        "totalPriceSet": money(total),
        "totalRefundedSet": money(refunded),
        "shippingLines": page(
            [{"taxLines": [{"priceSet": money(shipping_tax)}]}] if shipping_tax else []
        ),
        "lineItems": page(lines),
        "refunds": refunds or [],
    }


def refund(n: int, line_n: int, qty: int, subtotal: str, tax: str, created_at: str) -> dict:
    return {
        "id": f"gid://shopify/Refund/{n}",
        "createdAt": created_at,
        "refundLineItems": page(
            [
                {
                    "id": f"gid://shopify/RefundLineItem/{n}",
                    "quantity": qty,
                    "lineItem": {"id": f"gid://shopify/LineItem/{line_n}"},
                    "subtotalSet": money(subtotal),
                    "totalTaxSet": money(tax),
                }
            ]
        ),
    }


SHOP = {
    "name": "aiaxon-dev",
    "currencyCode": "ILS",
    "ianaTimezone": "Asia/Jerusalem",
    "taxesIncluded": True,
}

THROTTLE = {"maximumAvailable": 2000.0, "currentlyAvailable": 1900, "restoreRate": 100.0}


class FakeShopify:
    """Answers our four queries from lists the test can change between syncs.

    Orders come 2 per page, to exercise paging. Records every request.
    """

    def __init__(self, products, variants, orders):
        self.products, self.variants, self.orders = products, variants, orders
        self.requests: list[dict] = []
        self.tokens: list[str] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.tokens.append(request.headers["X-Shopify-Access-Token"])
        query, variables = body["query"], body["variables"]
        if "query Products" in query:
            data = {"products": page(self.products)}
        elif "query Variants" in query:
            data = {"productVariants": page(self.variants)}
        elif "query Orders" in query:
            start = int(variables.get("after") or 0)
            chunk = self.orders[start : start + 2]
            more = start + 2 < len(self.orders)
            data = {"orders": page(chunk, more, str(start + 2) if more else None)}
        else:
            data = {"shop": SHOP}
        return httpx2.Response(
            200, json={"data": data, "extensions": {"cost": {"throttleStatus": THROTTLE}}}
        )
