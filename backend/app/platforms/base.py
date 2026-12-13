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
