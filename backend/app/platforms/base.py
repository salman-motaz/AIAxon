"""The store-platform interface. Business code talks only to this, never to a
vendor directly (intent §14 rule 6), so WooCommerce or others can be added later
without touching it."""

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Protocol

# Gives a valid access token each time it is called (renewed when about to expire),
# so a sync that runs longer than the token's life keeps working.
TokenProvider = Callable[[], Awaitable[str]]


class InvalidCallback(Exception):
    """The platform's redirect back to us is not genuine or not complete."""


class PlatformAuthError(Exception):
    """The platform refused to give or renew an access token."""


class InvalidWebhook(Exception):
    """A webhook that is not genuinely from the platform (bad signature) or incomplete."""


class PlatformDataError(Exception):
    """Reading data from the platform failed. The message never contains a token."""


@dataclass(frozen=True)
class AccessGrant:
    """Tokens from the platform. repr=False: printing a grant never shows a token."""

    access_token: str = field(repr=False)
    scopes: str
    expires_at: datetime | None  # None = does not expire
    refresh_token: str | None = field(default=None, repr=False)
    refresh_expires_at: datetime | None = None


# ---- Store data in one shape for every platform -------------------------------
# Money is always Decimal (never float). Times are timezone-aware (UTC from Shopify).
# `platform_id` is the platform's own id, e.g. "gid://shopify/Order/123".


@dataclass(frozen=True)
class RawRecord:
    """One object exactly as the platform sent it, saved before any processing."""

    kind: str  # "product", "variant", "order"
    platform_id: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class ShopData:
    name: str
    currency: str  # ISO 4217, e.g. "ILS"
    timezone: str  # IANA, e.g. "Asia/Jerusalem"
    taxes_included: bool  # do the store's prices include VAT?


@dataclass(frozen=True)
class ProductData:
    platform_id: str
    title: str
    product_type: str
    vendor: str
    status: str  # ACTIVE / DRAFT / ARCHIVED
    tags: tuple[str, ...]
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class StockData:
    location_platform_id: str
    location_name: str
    available: int  # can be sold now
    on_hand: int | None  # physically in the location (available + reserved ...)


@dataclass(frozen=True)
class VariantData:
    platform_id: str
    product_platform_id: str
    title: str
    sku: str | None
    price: Decimal  # as shown in the store (includes VAT if the store's prices do)
    compare_at_price: Decimal | None
    tracked: bool  # does the platform count stock for it?
    stock: tuple[StockData, ...]
    # Purchase cost of one unit from the store's own cost field (no VAT, store currency).
    # None = the field is empty. Read only: we never write a cost back to the store.
    cost: Decimal | None = None


@dataclass(frozen=True)
class OrderLineData:
    platform_id: str
    variant_platform_id: str | None  # None if the product was deleted since
    product_platform_id: str | None
    title: str
    sku: str | None
    quantity: int
    unit_price: Decimal  # price per unit before discounts
    discount: Decimal  # all discounts on this line together
    tax: Decimal  # tax on this line (inside the price if taxes_included)


@dataclass(frozen=True)
class RefundLineData:
    platform_id: str
    refund_platform_id: str
    line_platform_id: str  # which order line was returned
    refunded_at: datetime
    quantity: int
    subtotal: Decimal  # money returned for the units (tax inside if taxes_included)
    tax: Decimal
    # Did the units go back to stock (so they can be sold again)? None = the platform
    # did not say. Counts in the full contribution margin (M-2.4).
    restocked: bool | None = None


@dataclass(frozen=True)
class OrderData:
    platform_id: str
    name: str  # e.g. "#1002"
    processed_at: datetime  # when the sale happened: use this as the sale date
    created_at: datetime  # when the order object was created (imports: later than the sale)
    updated_at: datetime
    cancelled_at: datetime | None
    currency: str
    taxes_included: bool
    is_test: bool
    financial_status: str | None
    subtotal: Decimal
    total_discounts: Decimal
    shipping: Decimal  # shipping charged (tax inside if taxes_included)
    shipping_tax: Decimal
    total_tax: Decimal
    total_price: Decimal
    total_refunded: Decimal
    lines: tuple[OrderLineData, ...]
    refund_lines: tuple[RefundLineData, ...]
    # How many shipping lines (deliveries) the order has; 0 = nothing shipped (picked up).
    # None = not known.
    shipping_lines: int | None = None
    # What the payment provider kept from this order (store currency). None = not known
    # (the provider does not report it): never taken as 0.
    payment_fees: Decimal | None = None
    # Shipping money given back in refunds (VAT inside). None = not known.
    shipping_refunded: Decimal | None = None


@dataclass(frozen=True)
class WebhookEvent:
    """A verified webhook, as the platform sent it."""

    platform_store_id: str  # which store it is about, e.g. aiaxon-dev.myshopify.com
    topic: str  # the platform's name for it, e.g. orders/create
    delivery_key: str  # same on every retry of the same event: used to save it once
    payload: dict[str, Any]


@dataclass(frozen=True)
class Change:
    """What a webhook says changed, in our own words."""

    kind: str  # "order" / "product" / "stock" / "uninstalled"
    platform_id: str | None  # the object to read again (None for "uninstalled")


class StorePlatform(Protocol):
    name: str  # stored in core.stores.platform

    def normalize_store_id(self, raw: str) -> str:
        """The platform's id for a store, from what the owner typed. ValueError if invalid."""

    def authorization_url(self, store_id: str, state: str, redirect_uri: str) -> str:
        """Where to send the owner to approve access."""

    def verify_callback(self, params: Mapping[str, str]) -> None:
        """Raise InvalidCallback unless the redirect back really comes from the platform."""

    async def exchange_code(self, store_id: str, code: str) -> AccessGrant: ...

    async def refresh(self, store_id: str, refresh_token: str) -> AccessGrant: ...

    # ---- Reading store data (S-1.3). Read-only: nothing here changes the store. ----

    async def shop(self, store_id: str, token: TokenProvider) -> ShopData: ...

    def products(
        self, store_id: str, token: TokenProvider
    ) -> AsyncIterator[tuple[RawRecord, ProductData]]:
        """Every product of the store."""

    def variants(
        self, store_id: str, token: TokenProvider
    ) -> AsyncIterator[tuple[RawRecord, VariantData]]:
        """Every variant (the thing that is sold and stocked), with its stock per location."""

    def orders(
        self, store_id: str, token: TokenProvider, since: datetime
    ) -> AsyncIterator[tuple[RawRecord, OrderData]]:
        """Orders whose sale happened at or after `since`, oldest first, with lines and returns."""

    def orders_changed(
        self, store_id: str, token: TokenProvider, since: datetime
    ) -> AsyncIterator[tuple[RawRecord, OrderData]]:
        """Orders created or changed (paid, refunded, cancelled ...) at or after `since`."""

    async def order(
        self, store_id: str, token: TokenProvider, order_id: str
    ) -> tuple[RawRecord, OrderData] | None:
        """One order read again; None if it no longer exists."""

    async def product(
        self, store_id: str, token: TokenProvider, product_id: str
    ) -> tuple[RawRecord, ProductData, list[tuple[RawRecord, VariantData]]] | None:
        """One product with its variants; None if it was deleted."""

    async def stock(
        self, store_id: str, token: TokenProvider, stock_id: str
    ) -> tuple[RawRecord, VariantData] | None:
        """The variant whose stock changed, with its stock now."""

    # ---- Webhooks (S-1.4) ----

    def verify_webhook(self, body: bytes, headers: Mapping[str, str]) -> WebhookEvent:
        """Raise InvalidWebhook unless the platform really sent it (signature on the body)."""

    def webhook_change(self, event: WebhookEvent) -> Change | None:
        """What changed; None for a topic we don't use."""

    async def ensure_webhooks(self, store_id: str, token: TokenProvider, url: str) -> list[str]:
        """Subscribe the store to our webhooks at `url` (once). Returns the topics added."""


# ---- Changing the store (M-3.5). Only the executor (app/actions/executor.py) uses this,
# and only after the owner approved a decision. ----


class PlatformWriteError(Exception):
    """The platform refused or failed a change. The message never contains a token."""


@dataclass(frozen=True)
class PriceData:
    """A variant's price now, read from the platform itself (not our copy)."""

    price: Decimal
    compare_at_price: Decimal | None  # the "was" price; None = empty
    currency: str | None = None  # the platform's currency for it; None = the store's own


@dataclass(frozen=True)
class BundleRef:
    """The product the platform made for a bundle: what undo deletes and checks."""

    product_ref: str
    variant_ref: str


@dataclass(frozen=True)
class BundleData:
    """A bundle product as the platform has it now (undo compares it with what we made)."""

    title: str
    status: str  # DRAFT / ACTIVE / ARCHIVED
    prices: tuple[Decimal, ...]  # one per variant; we make exactly one


class StoreWriter(Protocol):
    """Writes to one store, bound to it (and its token) when it is made.

    Every id is the platform's own id (core.variants.platform_id ...). A bundle is made
    in steps (create as a draft -> price -> publish) so the executor can save its id
    before anything else and delete it if a later step fails.
    """

    async def read_variant_price(self, variant_id: str) -> PriceData | None:
        """The variant's price now; None if it no longer exists."""

    async def set_variant_price(
        self, product_id: str, variant_id: str, price: Decimal, compare_at_price: Decimal | None
    ) -> None:
        """Set both fields exactly (None empties compare_at). PlatformWriteError if refused."""

    async def create_bundle(
        self, title: str, product_ids: list[str], product_titles: list[str]
    ) -> BundleRef:
        """A new DRAFT product (not for sale yet), tagged, listing the products."""

    async def set_bundle_price(self, ref: BundleRef, price: Decimal) -> None:
        """Its one variant at `price`, not counting stock (sold from the two products')."""

    async def publish_bundle(self, ref: BundleRef) -> None:
        """Make it ACTIVE (for sale)."""

    async def read_bundle(self, ref: BundleRef) -> BundleData | None:
        """The bundle now; None if it no longer exists."""

    async def delete_bundle(self, ref: BundleRef) -> None:
        """Delete a product made by create_bundle (never any other product)."""
