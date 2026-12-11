"""Shopify OAuth checks (S-1.1): store address, HMAC, authorize URL, token parsing."""

import hashlib
import hmac
import time
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from app.platforms.base import InvalidCallback, PlatformAuthError
from app.platforms.shopify import ShopifyPlatform


def shopify(secret="hush", transport=None):
    return ShopifyPlatform("client-id", secret, "read_products,read_orders", transport)


def signed(params: dict, secret="test-secret") -> dict:
    """Callback params with a valid hmac, computed independently of our code."""
    message = "&".join(f"{k}={v}" for k, v in sorted(params.items()))
    digest = hmac.new(secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    return {**params, "hmac": digest}


def callback_params(**overrides):
    params = {
        "code": "abc123",
        "shop": "aiaxon-dev.myshopify.com",
        "state": "random-state",
        "timestamp": str(int(time.time())),
        **overrides,
    }
    return signed(params)


# --- store address ---


@pytest.mark.parametrize(
    "typed",
    [
        "aiaxon-dev",
        "aiaxon-dev.myshopify.com",
        " AIAXON-DEV.myshopify.com ",
        "https://aiaxon-dev.myshopify.com/",
    ],
)
def test_store_address_forms_are_accepted(typed):
    assert shopify().normalize_store_id(typed) == "aiaxon-dev.myshopify.com"


@pytest.mark.parametrize(
    "typed",
    [
        "evil.com",
        "aiaxon-dev.myshopify.com.evil.com",
        "-bad.myshopify.com",
        "a/b.myshopify.com",
        "",
    ],
)
def test_other_addresses_are_refused(typed):
    with pytest.raises(ValueError):
        shopify().normalize_store_id(typed)


# --- HMAC ---


def test_hmac_matches_shopifys_documented_example():
    # The worked example from Shopify's OAuth docs (shared secret "hush").
    params = {
        "code": "0907a61c0c8d55e99db179b68161bc00",
        "shop": "some-shop.myshopify.com",
        "state": "0.6784241404160823",
        "timestamp": "1337178173",
    }
    assert (
        shopify("hush").callback_signature(params)
        == "700e2dadb827fcc8609e9d5ce208b2e9cdaab9df07390d2cbca10d7c328fc4bf"
    )


def test_genuine_callback_passes():
    shopify("test-secret").verify_callback(callback_params())


@pytest.mark.parametrize(
    "tamper",
    [
        lambda p: {**p, "shop": "other-shop.myshopify.com"},  # changed after signing
        lambda p: {**p, "hmac": "0" * 64},
        lambda p: {k: v for k, v in p.items() if k != "hmac"},
    ],
)
def test_tampered_callback_is_refused(tamper):
    with pytest.raises(InvalidCallback):
        shopify("test-secret").verify_callback(tamper(callback_params()))


def test_signed_with_another_secret_is_refused():
    with pytest.raises(InvalidCallback):
        shopify("our-secret").verify_callback(callback_params())  # signed with test-secret


def test_old_callback_is_refused():
    with pytest.raises(InvalidCallback):
        shopify("test-secret").verify_callback(callback_params(timestamp="1337178173"))


def test_callback_for_a_non_shopify_host_is_refused():
    with pytest.raises(InvalidCallback):
        shopify("test-secret").verify_callback(callback_params(shop="evil.com"))


# --- authorize URL and tokens ---


def test_authorization_url():
    url = shopify().authorization_url("aiaxon-dev.myshopify.com", "st4te", "https://api.example/cb")
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == (
        "https",
        "aiaxon-dev.myshopify.com",
        "/admin/oauth/authorize",
    )
    assert parse_qs(parts.query) == {
        "client_id": ["client-id"],
        "scope": ["read_products,read_orders"],
        "redirect_uri": ["https://api.example/cb"],
        "state": ["st4te"],
    }


@pytest.mark.anyio
async def test_code_exchange_asks_for_expiring_tokens():
    sent = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent["url"] = str(request.url)
        sent["body"] = parse_qs(request.content.decode())
        return httpx2.Response(
            200,
            json={
                "access_token": "shpat_new",
                "scope": "read_orders",
                "expires_in": 3600,
                "refresh_token": "shprt_new",
                "refresh_token_expires_in": 7776000,
            },
        )

    grant = await shopify("s3cret", httpx2.MockTransport(handler)).exchange_code(
        "aiaxon-dev.myshopify.com", "the-code"
    )
    assert sent["url"] == "https://aiaxon-dev.myshopify.com/admin/oauth/access_token"
    assert sent["body"]["expiring"] == ["1"] and sent["body"]["code"] == ["the-code"]
    assert grant.access_token == "shpat_new" and grant.refresh_token == "shprt_new"
    assert grant.expires_at is not None and grant.refresh_expires_at is not None
    assert "shpat_new" not in repr(grant) and "shprt_new" not in repr(grant)


@pytest.mark.anyio
async def test_refused_token_request_raises_without_secret_in_message():
    transport = httpx2.MockTransport(
        lambda request: httpx2.Response(401, json={"error": "invalid_request"})
    )
    with pytest.raises(PlatformAuthError) as error:
        await shopify("s3cret", transport).refresh("aiaxon-dev.myshopify.com", "shprt_old")
    assert "s3cret" not in str(error.value) and "shprt_old" not in str(error.value)
