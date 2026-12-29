"""Shopify GraphQL answers for tests, shaped like the real ones from aiaxon-dev
(amounts come as strings such as "268.8", ids as gid://shopify/...)."""

import json
from datetime import datetime

import httpx2

LOCATION = {"id": "gid://shopify/Location/1", "name": "Shop location"}
TOKEN = "shpat_TOP_SECRET_SYNC"
CLIENT_SECRET = "test-client-secret"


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


def variant(
    n: int,
    product_n: int,
    price: str = "59.90",
    stock: dict | None = None,
    cost: str | None = None,  # Shopify's "Cost per item"; None = left empty
    sku: str | None = None,
    tracked: bool = True,  # "Track quantity" in the store
) -> dict:
    stock = {LOCATION["id"]: 120} if stock is None else stock
    return {
        "id": f"gid://shopify/ProductVariant/{n}",
        "title": "Default Title",
        "sku": sku,
        "price": price,
        "compareAtPrice": None,
        "product": {"id": f"gid://shopify/Product/{product_n}"},
        "inventoryItem": {
            "id": f"gid://shopify/InventoryItem/{n}",
            "tracked": tracked,
            "unitCost": {"amount": cost, "currencyCode": "ILS"} if cost else None,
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
    updated_at: str = "2026-12-11T18:17:15Z",
    transactions: list | None = None,
    currency: str = "ILS",  # Order.currencyCode
) -> dict:
    return {
        "id": f"gid://shopify/Order/{n}",
        "name": f"#{n}",
        "processedAt": processed_at,
        "createdAt": "2026-12-11T18:17:15Z",
        "updatedAt": updated_at,
        "cancelledAt": None,
        "currencyCode": currency,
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
        "transactions": transactions or [],
    }


def transaction(
    kind: str = "SALE",
    gateway: str = "shopify_payments",
    fees: tuple[str, ...] = (),
    status: str = "SUCCESS",
) -> dict:
    """A payment of the order. `fees` is filled by Shopify only for Shopify Payments."""
    return {
        "kind": kind,
        "status": status,
        "gateway": gateway,
        "fees": [{"amount": {"amount": fee, "currencyCode": "ILS"}} for fee in fees],
    }


def refund(
    n: int,
    line_n: int,
    qty: int,
    subtotal: str,
    tax: str,
    created_at: str,
    restock: str | None = "RETURN",  # Shopify's restockType; None = field not sent
    shipping: tuple[str, str] | None = None,  # refunded shipping (subtotal, tax)
) -> dict:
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
                    "restockType": restock,
                }
            ]
        ),
        "refundShippingLines": page(
            [{"subtotalAmountSet": money(shipping[0]), "taxAmountSet": money(shipping[1])}]
            if shipping
            else []
        ),
    }


SHOP = {
    "name": "aiaxon-dev",
    "currencyCode": "ILS",
    "ianaTimezone": "Asia/Jerusalem",
    "taxesIncluded": True,
}

THROTTLE = {"maximumAvailable": 2000.0, "currentlyAvailable": 1900, "restoreRate": 100.0}


def operation(query: str) -> str:
    """The GraphQL operation's name ("VariantsUpdate"), "" for an unnamed query."""
    words = query.strip().split(maxsplit=2)
    if len(words) >= 2 and words[0] in ("query", "mutation"):
        return words[1].split("(")[0].split("{")[0]
    return ""


class FakeShopify:
    """Answers our queries from lists the test can change between syncs.

    Orders come 2 per page, to exercise paging. Records every request.
    """

    def __init__(self, products, variants, orders):
        self.products, self.variants, self.orders = products, variants, orders
        self.webhooks: list[dict] = []
        self.requests: list[dict] = []
        self.tokens: list[str] = []
        # Writes (M-3.5): which VariantsUpdate calls (1 = the first) answer with userErrors,
        # and the products made by BundleCreate.
        self.fail_updates: set[int] = set()
        self.updates = 0
        self.created: list[dict] = []
        # Faults by operation name and call number (1 = first call of that operation):
        #   "502"           answer 502, change NOT applied
        #   "502_applied"   apply the change, then answer 502
        #   "timeout"       apply the change, then the answer never comes (ReadTimeout)
        #   "timeout_before" the request times out before Shopify did anything
        # broken_reads: VariantPrice / BundleRead answer 403 (cannot read the store).
        self.faults: dict[tuple[str, int], str] = {}
        self.calls: dict[str, int] = {}
        self.broken_reads = False
        self.currency = SHOP["currencyCode"]

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        self.tokens.append(request.headers["X-Shopify-Access-Token"])
        query, variables = body["query"], body["variables"]
        op = operation(query)
        self.calls[op] = self.calls.get(op, 0) + 1
        fault = self.faults.get((op, self.calls[op]))
        if self.broken_reads and op in ("VariantPrice", "BundleRead"):
            return httpx2.Response(403, json={"errors": "nope"})
        if fault == "502":
            return httpx2.Response(502, json={"errors": "bad gateway"})
        if fault == "timeout_before":
            raise httpx2.ReadTimeout("timed out", request=request)
        response = self.answer(query, variables)
        if fault == "502_applied":
            return httpx2.Response(502, json={"errors": "bad gateway"})
        if fault == "timeout":
            raise httpx2.ReadTimeout("timed out", request=request)
        return response

    def answer(self, query: str, variables: dict) -> httpx2.Response:
        if "query Products" in query:
            data = {"products": page(self.products)}
        elif "query Variants" in query:
            data = {"productVariants": page(self.variants)}
        elif "query Orders" in query:
            data = {"orders": self.orders_page(variables)}
        elif "query Order(" in query:
            data = {"order": self.find(self.orders, variables["id"])}
        elif "query Product(" in query:
            data = {"product": self.product_with_variants(variables["id"])}
        elif "query Stock(" in query:
            found = [v for v in self.variants if v["inventoryItem"]["id"] == variables["id"]]
            data = {"inventoryItem": {"variant": found[0]} if found else None}
        elif "query VariantPrice" in query:
            found = self.find(self.variants + self.created_variants(), variables["id"])
            data = {"shop": {"currencyCode": self.currency}, "productVariant": found}
        elif "query BundleRead" in query:
            data = {"product": self.find(self.created, variables["id"])}
        elif "mutation BundlePublish" in query:
            found = self.find(self.created, variables["product"]["id"])
            if found:
                found["status"] = variables["product"]["status"]
            data = {
                "productUpdate": {
                    "product": found and {"id": found["id"], "status": found["status"]},
                    "userErrors": [] if found else [{"field": ["id"], "message": "gone"}],
                }
            }
        elif "mutation VariantsUpdate" in query:
            data = {"productVariantsBulkUpdate": self.update_variants(variables)}
        elif "mutation BundleCreate" in query:
            data = {"productCreate": self.create_product(variables["product"])}
        elif "mutation BundleDelete" in query:
            data = {"productDelete": self.delete_product(variables["input"]["id"])}
        elif "query Webhooks" in query:
            data = {"webhookSubscriptions": page(self.webhooks)}
        elif "mutation Subscribe" in query:
            sub = {
                "id": f"gid://shopify/WebhookSubscription/{len(self.webhooks) + 1}",
                "topic": variables["topic"],
                "uri": variables["sub"]["uri"],
                "includeFields": variables["sub"]["includeFields"],
            }
            self.webhooks.append(sub)
            data = {
                "webhookSubscriptionCreate": {
                    "webhookSubscription": {"id": sub["id"]},
                    "userErrors": [],
                }
            }
        else:
            data = {"shop": SHOP}
        return httpx2.Response(
            200, json={"data": data, "extensions": {"cost": {"throttleStatus": THROTTLE}}}
        )

    def orders_page(self, variables: dict) -> dict:
        # search looks like: processed_at:>='2025-12-13T12:00:00Z' (or updated_at)
        field, since = variables["search"].split(":>=")
        since = datetime.fromisoformat(since.strip("'"))
        key = "processedAt" if field == "processed_at" else "updatedAt"
        matching = [o for o in self.orders if datetime.fromisoformat(o[key]) >= since]
        start = int(variables.get("after") or 0)
        chunk = matching[start : start + 2]
        more = start + 2 < len(matching)
        return page(chunk, more, str(start + 2) if more else None)

    def created_variants(self) -> list[dict]:
        return [v for p in self.created for v in p["variants"]["nodes"]]

    def update_variants(self, variables: dict) -> dict:
        self.updates += 1
        if self.updates in self.fail_updates:
            return {
                "productVariants": None,
                "userErrors": [{"field": ["variants", "0", "price"], "message": "refused"}],
            }
        changed = []
        for change in variables["variants"]:
            node = self.find(self.variants + self.created_variants(), change["id"])
            if node is None:
                return {
                    "productVariants": None,
                    "userErrors": [{"field": ["variants"], "message": "not found"}],
                }
            if "price" in change:
                node["price"] = change["price"]
            if "compareAtPrice" in change:
                node["compareAtPrice"] = change["compareAtPrice"]
            if "inventoryItem" in change:
                node["inventoryItem"] = {**node["inventoryItem"], **change["inventoryItem"]}
            changed.append(
                {"id": node["id"], "price": node["price"], "compareAtPrice": node["compareAtPrice"]}
            )
        return {"productVariants": changed, "userErrors": []}

    def create_product(self, fields: dict) -> dict:
        n = 900 + self.calls.get("BundleCreate", 0)
        variant_node = {
            "id": f"gid://shopify/ProductVariant/{n}",
            "price": "0.00",
            "compareAtPrice": None,
            "inventoryItem": {"tracked": True},
        }
        product_node = {
            **fields,
            "id": f"gid://shopify/Product/{n}",
            "variants": {"nodes": [variant_node]},
        }
        self.created.append(product_node)
        return {
            "product": {
                "id": product_node["id"],
                "variants": {"nodes": [{"id": variant_node["id"]}]},
            },
            "userErrors": [],
        }

    def delete_product(self, product_id: str) -> dict:
        found = self.find(self.created, product_id)
        if found is None:
            return {"deletedProductId": None, "userErrors": [{"field": ["id"], "message": "gone"}]}
        self.created.remove(found)
        return {"deletedProductId": product_id, "userErrors": []}

    @staticmethod
    def find(nodes: list, node_id: str):
        return next((n for n in nodes if n["id"] == node_id), None)

    def product_with_variants(self, product_id: str):
        found = self.find(self.products, product_id)
        if found is None:
            return None
        mine = [v for v in self.variants if v["product"]["id"] == product_id]
        return {**found, "variants": page(mine)}


def catalog_and_orders():
    products = [product(1, "מטריה"), product(2, "חולצת קיץ")]
    variants = [variant(10, 1, "59.90"), variant(20, 2, "39.90")]
    orders = [
        order(1001, "2025-12-20T10:00:00Z", [line(1, 10, "59.9", 2, "18.27")], "119.8", "18.27"),
        order(
            1002,
            "2026-03-01T10:00:00Z",
            [line(2, 20, "39.9", 1, "6.09")],
            "69.9",
            "10.67",
            shipping="30.0",
            shipping_tax="4.58",
            refunds=[refund(5, 2, 1, "39.9", "6.09", "2026-03-05T09:00:00Z")],
            refunded="39.9",
        ),
        order(
            1003,
            "2026-06-01T10:00:00Z",
            [line(3, 10, "59.9", 1, "9.14")],
            "59.9",
            "9.14",
            test=True,
        ),
    ]
    return products, variants, orders
