"""Seed the Shopify development store: products with stock and costs, then orders.

    make seed-store                 # products + all orders (about 1 hour: 5 orders / minute)
    make seed-store ARGS=--dry-run  # show the plan, touch nothing

Safe to run again: existing products and orders (found by their tags) are skipped,
so a stopped run continues where it ended. Refuses to run on anything but a
development store.
"""

import argparse
import os
import sys
import time
from collections import Counter

from scripts.seed_dev_store.catalog import PRODUCTS
from scripts.seed_dev_store.orders import HISTORY_END, STORE_TZ, plan_orders
from scripts.seed_dev_store.shopify_admin import ShopifyAdmin, ShopifyError
from scripts.seed_dev_store.shopify_inputs import order_input, product_input

DEFAULT_ORDERS = 250
SECONDS_PER_ORDER = 12.5  # development stores accept at most 5 new orders per minute

SHOP_QUERY = """
{ shop { name myshopifyDomain currencyCode plan { partnerDevelopment } }
  locations(first: 5) { nodes { id name isActive } } }
"""
SEED_PRODUCTS_QUERY = """
query($after: String) {
  products(first: 100, after: $after, query: "tag:aiaxon-seed") {
    nodes { handle variants(first: 1) { nodes { id } } }
    pageInfo { hasNextPage endCursor }
  }
}
"""
SEED_ORDERS_QUERY = """
query($after: String) {
  orders(first: 100, after: $after, query: "tag:aiaxon-seed") {
    nodes { tags }
    pageInfo { hasNextPage endCursor }
  }
}
"""
PRODUCT_SET = """
mutation($input: ProductSetInput!) {
  productSet(input: $input, synchronous: true) {
    product { handle variants(first: 1) { nodes { id } } }
    userErrors { field message }
  }
}
"""
ORDER_CREATE = """
mutation($order: OrderCreateOrderInput!, $options: OrderCreateOptionsInput) {
  orderCreate(order: $order, options: $options) {
    order { id name }
    userErrors { field message }
  }
}
"""


def all_nodes(admin: ShopifyAdmin, query: str, key: str) -> list[dict]:
    nodes, after = [], None
    while True:
        page = admin.graphql(query, {"after": after})[key]
        nodes += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return nodes
        after = page["pageInfo"]["endCursor"]


def print_plan(orders) -> None:
    units = Counter()
    by_month = Counter()
    for order in orders:
        by_month[order.processed_at.astimezone(STORE_TZ).strftime("%Y-%m")] += 1
        for line in order.lines:
            units[line.product.handle] += line.quantity
    revenue = sum(order.total for order in orders)
    print(f"{len(PRODUCTS)} products, {len(orders)} orders, ₪{revenue} in total")
    print("orders per month:", ", ".join(f"{m}: {n}" for m, n in sorted(by_month.items())))
    print("units per product:")
    for product in PRODUCTS:
        note = f"  <- {product.case}" if product.case else ""
        print(f"  {units[product.handle]:4d}  {product.handle}{note}")


def check_dev_store(admin: ShopifyAdmin) -> str:
    data = admin.graphql(SHOP_QUERY)
    shop = data["shop"]
    if not shop["plan"]["partnerDevelopment"]:
        sys.exit(f"Refusing: {shop['myshopifyDomain']} is not a development store.")
    if shop["currencyCode"] != "ILS":
        sys.exit(f"Refusing: store currency is {shop['currencyCode']}, expected ILS.")
    location = next((loc for loc in data["locations"]["nodes"] if loc["isActive"]), None)
    if location is None:
        sys.exit("No active location in the store.")
    print(f"Store: {shop['name']} ({shop['myshopifyDomain']}), development store, ILS")
    return location["id"]


def seed_products(admin: ShopifyAdmin, location_id: str) -> dict[str, str]:
    existing = {
        node["handle"]: node["variants"]["nodes"][0]["id"]
        for node in all_nodes(admin, SEED_PRODUCTS_QUERY, "products")
    }
    for product in PRODUCTS:
        if product.handle in existing:
            continue
        result = admin.graphql(PRODUCT_SET, {"input": product_input(product, location_id)})
        payload = result["productSet"]
        if payload["userErrors"]:
            raise ShopifyError(f"{product.handle}: {payload['userErrors']}")
        existing[product.handle] = payload["product"]["variants"]["nodes"][0]["id"]
        print(f"  product created: {product.handle}")
    print(f"Products: {len(PRODUCTS)} in the store")
    return existing


def seed_orders(admin: ShopifyAdmin, orders, variant_ids: dict[str, str]) -> None:
    done = {
        tag
        for node in all_nodes(admin, SEED_ORDERS_QUERY, "orders")
        for tag in node["tags"]
        if tag.startswith("seed-order-")
    }
    todo = [order for order in orders if order.tag not in done]
    minutes = len(todo) * SECONDS_PER_ORDER / 60
    print(f"Orders: {len(done)} already there, {len(todo)} to create (about {minutes:.0f} min)")
    # Stock in the catalog is the stock *now*, so orders must not change it.
    options = {
        "inventoryBehaviour": "BYPASS",
        "sendReceipt": False,
        "sendFulfillmentReceipt": False,
    }
    for i, order in enumerate(todo, start=1):
        for attempt in range(3):
            result = admin.graphql(
                ORDER_CREATE, {"order": order_input(order, variant_ids), "options": options}
            )["orderCreate"]
            errors = result["userErrors"]
            if not errors:
                break
            if attempt < 2 and any("limit" in e["message"].lower() for e in errors):
                time.sleep(60)  # the per-minute limit: wait a full minute and retry
                continue
            raise ShopifyError(f"{order.tag}: {errors}")
        day = order.processed_at.astimezone(STORE_TZ).date()
        print(f"  {i}/{len(todo)} {result['order']['name']} ({order.tag}, {day})", flush=True)
        time.sleep(SECONDS_PER_ORDER)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--orders", type=int, default=DEFAULT_ORDERS)
    parser.add_argument("--dry-run", action="store_true", help="show the plan, touch nothing")
    parser.add_argument("--products-only", action="store_true")
    args = parser.parse_args()

    orders = plan_orders(PRODUCTS, args.orders, end=HISTORY_END)
    print_plan(orders)
    if args.dry_run:
        return

    try:
        shop = os.environ["DEV_STORE"]
        admin = ShopifyAdmin(
            shop, os.environ["DEV_STORE_CLIENT_ID"], os.environ["DEV_STORE_CLIENT_SECRET"]
        )
    except KeyError as missing:
        sys.exit(f"Set {missing} in .env (see README, 'Test data in the dev store').")

    location_id = check_dev_store(admin)
    variant_ids = seed_products(admin, location_id)
    if not args.products_only:
        seed_orders(admin, orders, variant_ids)
    print("Done.")


if __name__ == "__main__":
    main()
