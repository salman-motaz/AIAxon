"""The store-platform interface. Business code talks only to this, never to a
vendor directly (intent §14 rule 6), so WooCommerce or others can be added later
without touching it."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


class InvalidCallback(Exception):
    """The platform's redirect back to us is not genuine or not complete."""


class PlatformAuthError(Exception):
    """The platform refused to give or renew an access token."""


@dataclass(frozen=True)
class AccessGrant:
    """Tokens from the platform. repr=False: printing a grant never shows a token."""

    access_token: str = field(repr=False)
    scopes: str
    expires_at: datetime | None  # None = does not expire
    refresh_token: str | None = field(default=None, repr=False)
    refresh_expires_at: datetime | None = None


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
