"""Changing a Shopify store (M-3.5): prices and bundles, through the Admin GraphQL API.

Only the executor calls this, after the owner approved a decision
(app/actions/executor.py). It needs the scope write_products, which we never ask a
real store for unless SHOPIFY_WRITE_SCOPES says so (app/config.py).

- One variant per productVariantsBulkUpdate call, so when the second of three fails the
  executor knows exactly which ones changed and puts back only those.
- Mutations are never sent twice: a 5xx or a timeout may come after Shopify applied
  the change (ShopifyReader.query with retry_server_errors=False). The executor reads
  the store back instead, to see what really happened. Reads may still retry.
- A bundle is made in steps the executor drives: productCreate as a DRAFT (not for
  sale) -> price on its variant -> productUpdate to ACTIVE. So a half-made bundle is
  never on sale at 0.00, and its id is saved before any other call.
Money goes as strings ("84.00"), never as floats. Errors never contain the token.
"""

from decimal import Decimal
from html import escape

import httpx2

from app.platforms.base import (
    BundleData,
    BundleRef,
    PlatformDataError,
    PlatformWriteError,
    PriceData,
    TokenProvider,
)
from app.platforms.shopify_data import ShopifyReader

BUNDLE_TAG = "aiaxon-bundle"

# The shop's currency comes with it: prices are always in the shop's currency, and the
# executor refuses to change a price whose currency is not the store's.
VARIANT_PRICE_QUERY = """
query VariantPrice($id: ID!) {
  shop { currencyCode }
  productVariant(id: $id) { id price compareAtPrice }
}"""

BUNDLE_READ_QUERY = """
query BundleRead($id: ID!) {
  product(id: $id) {
    id title status
    variants(first: 5) { nodes { id price } }
  }
}"""

VARIANTS_UPDATE = """
mutation VariantsUpdate($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
  productVariantsBulkUpdate(productId: $productId, variants: $variants) {
    productVariants { id price compareAtPrice }
    userErrors { field message }
  }
}"""

BUNDLE_CREATE = """
mutation BundleCreate($product: ProductCreateInput!) {
  productCreate(product: $product) {
    product { id variants(first: 1) { nodes { id } } }
    userErrors { field message }
  }
}"""

BUNDLE_PUBLISH = """
mutation BundlePublish($product: ProductUpdateInput!) {
  productUpdate(product: $product) {
    product { id status }
    userErrors { field message }
  }
}"""

BUNDLE_DELETE = """
mutation BundleDelete($input: ProductDeleteInput!) {
  productDelete(input: $input) {
    deletedProductId
    userErrors { field message }
  }
}"""


def bundle_description(titles: list[str]) -> str:
    """The products in the bundle, as a list (titles escaped: they are store text)."""
    items = "".join(f"<li>{escape(title)}</li>" for title in titles)
    return f"<ul>{items}</ul>"


class ShopifyWriter:
    """Writes to one store (`shop`, e.g. aiaxon-dev.myshopify.com) with its token."""

    def __init__(self, reader: ShopifyReader, shop: str, token: TokenProvider):
        self._reader, self._shop, self._token = reader, shop, token

    async def _read(self, query: str, variables: dict) -> dict:
        try:
            return await self._reader.query(self._shop, self._token, query, variables)
        except (PlatformDataError, httpx2.HTTPError) as error:
            raise PlatformWriteError(f"Shopify read failed ({type(error).__name__})") from None

    async def _change(self, query: str, variables: dict, field: str) -> dict:
        """One mutation, sent once. A timeout or 5xx is an error, never a second try."""
        try:
            data = await self._reader.query(
                self._shop, self._token, query, variables, retry_server_errors=False
            )
        except (PlatformDataError, httpx2.HTTPError) as error:
            raise PlatformWriteError(f"Shopify change failed ({type(error).__name__})") from None
        result = data[field]
        if result.get("userErrors"):
            raise PlatformWriteError(f"Shopify refused: {result['userErrors'][0]['message']}")
        return result

    async def read_variant_price(self, variant_id: str) -> PriceData | None:
        data = await self._read(VARIANT_PRICE_QUERY, {"id": variant_id})
        node = data["productVariant"]
        if node is None:
            return None
        compare_at = node.get("compareAtPrice")
        return PriceData(
            Decimal(node["price"]),
            Decimal(compare_at) if compare_at else None,
            (data.get("shop") or {}).get("currencyCode"),
        )

    async def set_variant_price(
        self, product_id: str, variant_id: str, price: Decimal, compare_at_price: Decimal | None
    ) -> None:
        change = {
            "id": variant_id,
            "price": str(price),
            # null empties the field in Shopify: undo puts an empty "was" price back exactly.
            "compareAtPrice": None if compare_at_price is None else str(compare_at_price),
        }
        await self._change(
            VARIANTS_UPDATE,
            {"productId": product_id, "variants": [change]},
            "productVariantsBulkUpdate",
        )

    async def create_bundle(
        self, title: str, product_ids: list[str], product_titles: list[str]
    ) -> BundleRef:
        product = {
            "title": title,
            "descriptionHtml": bundle_description(product_titles),
            "status": "DRAFT",  # not for sale until its price is set (publish_bundle)
            "tags": [BUNDLE_TAG],
        }
        created = await self._change(BUNDLE_CREATE, {"product": product}, "productCreate")
        return BundleRef(created["product"]["id"], created["product"]["variants"]["nodes"][0]["id"])

    async def set_bundle_price(self, ref: BundleRef, price: Decimal) -> None:
        # Untracked: the bundle is sold from the two products' own stock.
        change = {"id": ref.variant_ref, "price": str(price), "inventoryItem": {"tracked": False}}
        await self._change(
            VARIANTS_UPDATE,
            {"productId": ref.product_ref, "variants": [change]},
            "productVariantsBulkUpdate",
        )

    async def publish_bundle(self, ref: BundleRef) -> None:
        await self._change(
            BUNDLE_PUBLISH,
            {"product": {"id": ref.product_ref, "status": "ACTIVE"}},
            "productUpdate",
        )

    async def read_bundle(self, ref: BundleRef) -> BundleData | None:
        node = (await self._read(BUNDLE_READ_QUERY, {"id": ref.product_ref}))["product"]
        if node is None:
            return None
        prices = tuple(Decimal(v["price"]) for v in node["variants"]["nodes"])
        return BundleData(node["title"], node["status"], prices)

    async def delete_bundle(self, ref: BundleRef) -> None:
        await self._change(BUNDLE_DELETE, {"input": {"id": ref.product_ref}}, "productDelete")
