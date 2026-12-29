"""Shopify writes (M-3.5): the GraphQL we send, checked against a MockTransport.

No network: tests/shopify_fixtures.py's FakeShopify answers. Writing needs the
scope write_products, which is never requested from a real store by default
(SHOPIFY_WRITE_SCOPES, empty).
"""

from decimal import Decimal

import httpx2
import pytest

from app.config import Settings
from app.platforms import get_platforms
from app.platforms.base import BundleData, BundleRef, PlatformWriteError, PriceData
from app.platforms.shopify import ShopifyPlatform
from app.platforms.shopify_data import ShopifyReader
from app.platforms.shopify_write import ShopifyWriter
from tests import shopify_fixtures as fx

SHOP = "aiaxon-dev.myshopify.com"
V10 = "gid://shopify/ProductVariant/10"
P1 = "gid://shopify/Product/1"

pytestmark = pytest.mark.anyio


@pytest.fixture
def shopify():
    return fx.FakeShopify(*fx.catalog_and_orders())


@pytest.fixture
def writer(shopify):
    async def token():
        return fx.TOKEN

    platform = ShopifyPlatform("id", fx.CLIENT_SECRET, "", httpx2.MockTransport(shopify.handler))
    return platform.writer(SHOP, token)


async def test_read_variant_price_from_shopify(writer, shopify):
    shopify.variants[0]["compareAtPrice"] = "70.00"

    price = await writer.read_variant_price(V10)

    assert price == PriceData(Decimal("59.90"), Decimal("70.00"), "ILS")  # the shop's currency
    assert shopify.requests[-1]["variables"] == {"id": V10}
    assert "shop { currencyCode }" in shopify.requests[-1]["query"]
    assert shopify.tokens[-1] == fx.TOKEN


async def test_read_a_deleted_variant_is_none(writer):
    assert await writer.read_variant_price("gid://shopify/ProductVariant/404") is None


async def test_set_price_sends_productVariantsBulkUpdate(writer, shopify):
    await writer.set_variant_price(P1, V10, Decimal("84.00"), Decimal("117.00"))

    body = shopify.requests[-1]
    assert "productVariantsBulkUpdate(productId: $productId, variants: $variants)" in body["query"]
    assert body["variables"] == {
        "productId": P1,
        "variants": [{"id": V10, "price": "84.00", "compareAtPrice": "117.00"}],
    }
    assert (shopify.variants[0]["price"], shopify.variants[0]["compareAtPrice"]) == (
        "84.00",
        "117.00",
    )


async def test_an_empty_compare_at_is_sent_as_null(writer, shopify):
    shopify.variants[0]["compareAtPrice"] = "117.00"
    await writer.set_variant_price(P1, V10, Decimal("117.00"), None)
    assert shopify.requests[-1]["variables"]["variants"] == [
        {"id": V10, "price": "117.00", "compareAtPrice": None}
    ]
    assert shopify.variants[0]["compareAtPrice"] is None


async def test_user_errors_are_a_failure(writer, shopify):
    shopify.fail_updates = {1}
    with pytest.raises(PlatformWriteError):
        await writer.set_variant_price(P1, V10, Decimal("84.00"), Decimal("117.00"))
    assert shopify.variants[0]["price"] == "59.90"


async def test_a_refused_request_is_a_failure_without_the_token(shopify):
    def refuse(request):
        return httpx2.Response(403, json={"errors": "write_products scope missing"})

    async def token():
        return fx.TOKEN

    platform = ShopifyPlatform("id", fx.CLIENT_SECRET, "", httpx2.MockTransport(refuse))
    with pytest.raises(PlatformWriteError) as error:
        await platform.writer(SHOP, token).set_variant_price(P1, V10, Decimal("1"), None)
    assert fx.TOKEN not in str(error.value)


async def test_create_bundle_makes_a_tagged_draft_with_no_price_yet(writer, shopify):
    ref = await writer.create_bundle("מטריה + חולצת קיץ", [P1, "gid://shopify/Product/2"],
                                     ["מטריה", "<b>"])  # fmt: skip

    create = shopify.requests[-1]
    assert "productCreate(product: $product)" in create["query"]
    product = create["variables"]["product"]
    assert product["title"] == "מטריה + חולצת קיץ"
    assert product["status"] == "DRAFT"  # never for sale at 0.00
    assert product["tags"] == ["aiaxon-bundle"]
    assert "<li>מטריה</li>" in product["descriptionHtml"]
    assert "<li>&lt;b&gt;</li>" in product["descriptionHtml"]  # titles are escaped
    assert await writer.read_bundle(ref) == BundleData(
        "מטריה + חולצת קיץ", "DRAFT", (Decimal("0.00"),)
    )


async def test_price_then_publish(writer, shopify):
    ref = await writer.create_bundle("A + B", [P1, P1], ["A", "B"])

    await writer.set_bundle_price(ref, Decimal("126.00"))
    await writer.publish_bundle(ref)

    price, publish = shopify.requests[-2:]
    assert price["variables"] == {
        "productId": ref.product_ref,
        "variants": [
            {"id": ref.variant_ref, "price": "126.00", "inventoryItem": {"tracked": False}}
        ],
    }
    assert "productUpdate(product: $product)" in publish["query"]
    assert publish["variables"] == {"product": {"id": ref.product_ref, "status": "ACTIVE"}}
    assert await writer.read_bundle(ref) == BundleData("A + B", "ACTIVE", (Decimal("126.00"),))


async def test_delete_bundle_sends_productDelete(writer, shopify):
    ref = await writer.create_bundle("A + B", [P1, P1], ["A", "B"])

    await writer.delete_bundle(ref)

    assert shopify.requests[-1]["variables"] == {"input": {"id": ref.product_ref}}
    assert shopify.created == []
    assert await writer.read_bundle(ref) is None
    with pytest.raises(PlatformWriteError):
        await writer.delete_bundle(BundleRef("gid://shopify/Product/404", "x"))


@pytest.mark.parametrize("fault", ["502", "502_applied", "timeout", "timeout_before"])
async def test_a_change_is_never_sent_twice(writer, shopify, fault):
    """A 5xx or a timeout may come after Shopify applied it: one call, then an error."""
    shopify.faults = {("BundleCreate", 1): fault}

    with pytest.raises(PlatformWriteError):
        await writer.create_bundle("A + B", [P1, P1], ["A", "B"])

    assert shopify.calls["BundleCreate"] == 1
    assert len(shopify.created) == (1 if fault in ("502_applied", "timeout") else 0)


async def test_a_price_change_is_never_sent_twice(writer, shopify):
    shopify.faults = {("VariantsUpdate", 1): "502"}
    with pytest.raises(PlatformWriteError):
        await writer.set_variant_price(P1, V10, Decimal("84.00"), None)
    assert shopify.calls["VariantsUpdate"] == 1


async def test_reads_still_retry_a_passing_server_error(shopify):
    shopify.faults = {("VariantPrice", 1): "502"}

    async def token():
        return fx.TOKEN

    async def no_wait(seconds):
        return None

    reader = ShopifyReader(httpx2.MockTransport(shopify.handler), sleep=no_wait)
    price = await ShopifyWriter(reader, SHOP, token).read_variant_price(V10)

    assert price.price == Decimal("59.90")
    assert shopify.calls["VariantPrice"] == 2


async def test_a_read_that_times_out_is_a_write_error(writer, shopify):
    shopify.faults = {("VariantPrice", 1): "timeout_before"}
    with pytest.raises(PlatformWriteError):
        await writer.read_variant_price(V10)


def test_no_write_scope_is_requested_by_default():
    settings = Settings(
        database_url="x", redis_url="x", app_env="test", shopify_client_id="id",
        shopify_client_secret="secret",
    )  # fmt: skip
    url = get_platforms(settings)["shopify"].authorization_url(SHOP, "state", "https://x/cb")
    assert "write_products" not in url
    assert settings.requested_shopify_scopes() == settings.shopify_scopes


def test_write_scope_only_through_its_own_setting():
    settings = Settings(
        database_url="x", redis_url="x", app_env="test", shopify_client_id="id",
        shopify_client_secret="secret", shopify_write_scopes="write_products",
    )  # fmt: skip
    assert settings.requested_shopify_scopes().endswith(",write_products")
    url = get_platforms(settings)["shopify"].authorization_url(SHOP, "state", "https://x/cb")
    assert "write_products" in url
