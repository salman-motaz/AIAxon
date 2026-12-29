"""App settings, read from environment variables.

Values come from docker-compose.yml (and .env) in development. Required
settings have no default on purpose: if one is missing, the app fails at
start instead of silently connecting to the wrong place.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str  # env: DATABASE_URL — contains a password, never log it
    redis_url: str  # env: REDIS_URL
    # production: the session cookie is sent over HTTPS only (app/login/sessions.py).
    app_env: Literal["development", "test", "production"]

    # Address of the website the owner opens. The API is reached through it at /api
    # (Vite proxy), so login cookies belong to this site. Google sends the owner back here.
    app_base_url: str = "http://localhost:5173"

    # Public HTTPS address of this API, where Shopify sends the owner back (ngrok in dev).
    public_base_url: str | None = None
    # Fernet key that encrypts store access tokens. Secret.
    token_encryption_key: SecretStr | None = None

    # The "AIAxon" app in the Shopify Dev Dashboard.
    shopify_client_id: str | None = None
    shopify_client_secret: SecretStr | None = None
    shopify_scopes: str = "read_products,read_inventory,read_locations,read_orders"
    # Extra scopes for changing prices and bundles (M-3.5), e.g. "write_products". Empty by
    # default: a real store is never asked for write access unless this is set on purpose.
    shopify_write_scopes: str = ""
    # The executor (app/actions/executor.py) changes a Shopify store only if its address is
    # in this comma list, e.g. "aiaxon-dev.myshopify.com". Empty = never (demo stores always).
    executor_stores: str = ""

    # "Sign in with Google": an OAuth client from Google Cloud Console. Empty = off.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None

    # Which LLM writes the decisions' explanations (app/llm/provider.py). "draft" =
    # a fixed Hebrew sentence, no network. "openai_compatible" = a real model, only
    # with LLM_API_KEY. Empty base URL / model = the defaults in provider.py.
    llm_provider: str = "draft"
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None

    # Who sends the alert emails (app/email/). "outbox" = FAKE: saved in the database,
    # never sent. It is the only one there is.
    email_provider: str = "outbox"

    # Who reads uploaded invoices (app/invoices/reader.py): "tesseract" or "fake"
    # (FAKE, text files only). Empty = tesseract if it is installed, else fake.
    invoice_reader: Literal["", "tesseract", "fake"] = ""

    # Ad results, read-only (app/ads/, intent §11 stage 1). Empty = off. "fake_meta" =
    # FAKE numbers, marked as fake everywhere. There is no real adapter.
    ads_provider: Literal["", "fake_meta"] = ""

    # make seed-decisions gives this account a demo store (sign up with it first).
    dev_account_email: str = "dev@aiaxon.local"

    def requested_shopify_scopes(self) -> str:
        """The scopes asked for on connect: read-only, plus SHOPIFY_WRITE_SCOPES if set."""
        extra = self.shopify_write_scopes.strip().strip(",")
        return f"{self.shopify_scopes},{extra}" if extra else self.shopify_scopes

    def executor_store_ids(self) -> set[str]:
        return {s.strip().lower() for s in self.executor_stores.split(",") if s.strip()}

    def public_url(self, path: str) -> str | None:
        """Full public address of one of our paths, or None when PUBLIC_BASE_URL is unset."""
        if not self.public_base_url:
            return None
        return f"{self.public_base_url.rstrip('/')}{path}"

    @field_validator(
        "public_base_url",
        "token_encryption_key",
        "shopify_client_id",
        "shopify_client_secret",
        "google_client_id",
        "google_client_secret",
        "llm_api_key",
        "llm_base_url",
        "llm_model",
        mode="before",
    )
    @classmethod
    def empty_means_not_set(cls, value):
        return value or None  # docker compose passes unset variables as ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
