"""Shopify adapter: OAuth authorization code grant for a standalone app, and
reading store data (shopify_data.py).

Docs: shopify.dev/docs/apps/build/authentication-authorization/authenticate-standalone-apps
New apps must use *expiring* offline tokens: the access token lives 1 hour and
comes with a refresh token (90 days). Every refresh returns a new pair.
"""

import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx2

from app.platforms.base import (
    AccessGrant,
    Change,
    InvalidCallback,
    InvalidWebhook,
    PlatformAuthError,
    TokenProvider,
    WebhookEvent,
)
from app.platforms.shopify_data import ShopifyReader, webhook_change
from app.platforms.shopify_write import ShopifyWriter

# Anchored at both ends, as the docs require: blocks evil.com and a.myshopify.com.evil.com.
SHOP_PATTERN = re.compile(r"^[a-z0-9][a-z0-9\-]*\.myshopify\.com$")
MAX_CALLBACK_AGE_SECONDS = 24 * 3600


class ShopifyPlatform:
    name = "shopify"
    connectable = True  # the owner connects it with OAuth; its data comes from syncs

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        scopes: str,
        transport: httpx2.AsyncBaseTransport | None = None,  # tests pass a fake one
    ):
        self._client_id = client_id
        self._client_secret = client_secret
        self._scopes = scopes
        self._transport = transport
        self._reader = ShopifyReader(transport)

    def normalize_store_id(self, raw: str) -> str:
        shop = raw.strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
        if "." not in shop:
            shop += ".myshopify.com"  # the owner typed just "aiaxon-dev"
        if not SHOP_PATTERN.fullmatch(shop):
            raise ValueError("not a myshopify.com store address")
        return shop

    def authorization_url(self, store_id: str, state: str, redirect_uri: str) -> str:
        query = urlencode(
            {
                "client_id": self._client_id,
                "scope": self._scopes,
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"https://{store_id}/admin/oauth/authorize?{query}"

    def callback_signature(self, params: Mapping[str, str]) -> str:
        """HMAC-SHA256 (hex) of the query without `hmac`, as Shopify computes it.

        Same encoding as Shopify's own Python library: escape the delimiters so a
        value cannot pretend to be another parameter, then sort and join with &.
        """
        pairs = []
        for key, value in params.items():
            if key in ("hmac", "signature"):
                continue
            key = key.replace("%", "%25").replace("=", "%3D")
            value = value.replace("%", "%25")
            pairs.append(f"{key}={value}".replace("&", "%26"))
        message = "&".join(sorted(pairs))
        return hmac.new(self._client_secret.encode(), message.encode(), hashlib.sha256).hexdigest()

    def verify_callback(self, params: Mapping[str, str]) -> None:
        received = params.get("hmac", "")
        # compare_digest takes the same time whatever matches, so the HMAC can't be guessed.
        if not received or not hmac.compare_digest(self.callback_signature(params), received):
            raise InvalidCallback("bad hmac")
        for required in ("code", "shop", "state", "timestamp"):
            if not params.get(required):
                raise InvalidCallback(f"missing {required}")
        try:
            self.normalize_store_id(params["shop"])
            age = time.time() - int(params["timestamp"])
        except ValueError:
            raise InvalidCallback("bad shop or timestamp") from None
        if abs(age) > MAX_CALLBACK_AGE_SECONDS:
            raise InvalidCallback("too old")

    async def exchange_code(self, store_id: str, code: str) -> AccessGrant:
        return await self._token_request(store_id, {"code": code, "expiring": "1"})

    async def refresh(self, store_id: str, refresh_token: str) -> AccessGrant:
        return await self._token_request(
            store_id, {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    async def _token_request(self, store_id: str, fields: dict) -> AccessGrant:
        body = {"client_id": self._client_id, "client_secret": self._client_secret, **fields}
        async with httpx2.AsyncClient(transport=self._transport, timeout=30) as client:
            response = await client.post(f"https://{store_id}/admin/oauth/access_token", data=body)
        if response.status_code != 200:
            # The body never contains our secret; it is Shopify's error message.
            raise PlatformAuthError(f"Shopify token request failed ({response.status_code})")
        data = response.json()
        now = datetime.now(UTC)

        def after(seconds):
            return now + timedelta(seconds=int(seconds)) if seconds else None

        return AccessGrant(
            access_token=data["access_token"],
            scopes=data.get("scope", ""),
            expires_at=after(data.get("expires_in")),
            refresh_token=data.get("refresh_token"),
            refresh_expires_at=after(data.get("refresh_token_expires_in")),
        )

    # ---- Webhooks ----

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> WebhookEvent:
        """Shopify signs the exact body with our client secret: base64(HMAC-SHA256).

        Must be checked on the raw bytes, before parsing: re-encoded JSON would differ.
        Docs: shopify.dev/docs/apps/build/webhooks/subscribe/https#step-5-verify-the-webhook
        """
        headers = {k.lower(): v for k, v in headers.items()}
        expected = base64.b64encode(
            hmac.new(self._client_secret.encode(), body, hashlib.sha256).digest()
        ).decode()
        if not hmac.compare_digest(expected, headers.get("x-shopify-hmac-sha256", "")):
            raise InvalidWebhook("bad hmac")
        try:
            shop = self.normalize_store_id(headers["x-shopify-shop-domain"])
            topic = headers["x-shopify-topic"]
            # Event-Id is the same on every retry of the same event.
            key = headers.get("x-shopify-event-id") or headers["x-shopify-webhook-id"]
            payload = json.loads(body)
        except (KeyError, ValueError):
            raise InvalidWebhook("missing header or bad body") from None
        return WebhookEvent(shop, topic, key, payload)

    def webhook_change(self, event: WebhookEvent) -> Change | None:
        return webhook_change(event.topic, event.payload)

    # ---- Reading store data: see shopify_data.py. ----

    async def shop(self, store_id: str, token: TokenProvider):
        return await self._reader.shop(store_id, token)

    def products(self, store_id: str, token: TokenProvider):
        return self._reader.products(store_id, token)

    def variants(self, store_id: str, token: TokenProvider):
        return self._reader.variants(store_id, token)

    def orders(self, store_id: str, token: TokenProvider, since: datetime):
        return self._reader.orders(store_id, token, since)

    def orders_changed(self, store_id: str, token: TokenProvider, since: datetime):
        return self._reader.orders(store_id, token, since, changed=True)

    async def order(self, store_id: str, token: TokenProvider, order_id: str):
        return await self._reader.order(store_id, token, order_id)

    async def product(self, store_id: str, token: TokenProvider, product_id: str):
        return await self._reader.product(store_id, token, product_id)

    async def stock(self, store_id: str, token: TokenProvider, stock_id: str):
        return await self._reader.stock(store_id, token, stock_id)

    async def ensure_webhooks(self, store_id: str, token: TokenProvider, url: str):
        return await self._reader.ensure_webhooks(store_id, token, url)

    # ---- Changing the store (M-3.5): see shopify_write.py. ----

    def writer(self, store_id: str, token: TokenProvider) -> ShopifyWriter:
        return ShopifyWriter(self._reader, store_id, token)
