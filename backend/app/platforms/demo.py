"""The demo platform (FAKE, M-3.5): a store that exists only in our own database.

A demo store (platform 'demo', `make seed-demo`) has no real shop behind it: its
products and variants are our own rows in core.products / core.variants. So "the
store" here IS our copy, and changing a price on the demo store changes that row.
It lets the whole approve -> change -> undo flow be shown without touching a real store.

Only the writing part (StoreWriter) exists. A demo store cannot be connected
(no OAuth: `connectable` is False, so /stores/connect/demo is 404) and is never
synced. Every query runs in the store's own session (Row-Level Security).

A bundle is a new row in core.products tagged 'aiaxon-bundle', made as a DRAFT with
one variant at 0.00, then priced (untracked) and set ACTIVE, the same steps as Shopify;
undo deletes exactly that row (and its variant, by cascade), and only a row with that tag.
"""

from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.platforms.base import BundleData, BundleRef, PlatformWriteError, PriceData

BUNDLE_TAG = "aiaxon-bundle"


class DemoWriter:
    def __init__(self, store_id: UUID, engine: AsyncEngine):
        self._store_id, self._engine = store_id, engine

    async def read_variant_price(self, variant_id: str) -> PriceData | None:
        async with store_session(self._store_id, self._engine) as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT price, compare_at_price FROM core.variants WHERE platform_id = :id"
                    ),
                    {"id": variant_id},
                )
            ).first()
        return PriceData(row.price, row.compare_at_price) if row else None

    async def set_variant_price(
        self, product_id: str, variant_id: str, price: Decimal, compare_at_price: Decimal | None
    ) -> None:
        async with store_session(self._store_id, self._engine) as conn:
            changed = await conn.execute(
                text("""
                    UPDATE core.variants v SET price = :price, compare_at_price = :compare_at
                    FROM core.products p
                    WHERE p.id = v.product_id AND p.platform_id = :product
                      AND v.platform_id = :variant
                """),
                {
                    "price": price,
                    "compare_at": compare_at_price,
                    "product": product_id,
                    "variant": variant_id,
                },
            )
        if changed.rowcount != 1:
            raise PlatformWriteError("demo variant not found")

    async def create_bundle(
        self, title: str, product_ids: list[str], product_titles: list[str]
    ) -> BundleRef:
        """A DRAFT product row with one variant at 0.00 (like Shopify), priced next."""
        ref = BundleRef(f"demo-bundle-{uuid4()}", f"demo-bundle-variant-{uuid4()}")
        async with store_session(self._store_id, self._engine) as conn:
            product = await conn.scalar(
                text("""
                    INSERT INTO core.products (store_id, platform_id, title, product_type,
                        status, tags, platform_created_at, platform_updated_at)
                    VALUES (:store, :pid, :title, 'Bundle', 'DRAFT', ARRAY[:tag], now(), now())
                    RETURNING id
                """),
                {
                    "store": self._store_id,
                    "pid": ref.product_ref,
                    "title": title,
                    "tag": BUNDLE_TAG,
                },
            )
            await conn.execute(
                text("""
                    INSERT INTO core.variants (store_id, product_id, platform_id, title, price,
                        tracked)
                    VALUES (:store, :product, :vid, 'Default Title', 0, true)
                """),
                {"store": self._store_id, "product": product, "vid": ref.variant_ref},
            )
        return ref

    async def set_bundle_price(self, ref: BundleRef, price: Decimal) -> None:
        async with store_session(self._store_id, self._engine) as conn:
            changed = await conn.execute(
                text(
                    "UPDATE core.variants SET price = :price, tracked = false"
                    " WHERE platform_id = :vid"
                ),
                {"price": price, "vid": ref.variant_ref},
            )
        if changed.rowcount != 1:
            raise PlatformWriteError("demo bundle not found")

    async def publish_bundle(self, ref: BundleRef) -> None:
        async with store_session(self._store_id, self._engine) as conn:
            changed = await conn.execute(
                text(
                    "UPDATE core.products SET status = 'ACTIVE'"
                    " WHERE platform_id = :pid AND :tag = ANY(tags)"
                ),
                {"pid": ref.product_ref, "tag": BUNDLE_TAG},
            )
        if changed.rowcount != 1:
            raise PlatformWriteError("demo bundle not found")

    async def read_bundle(self, ref: BundleRef) -> BundleData | None:
        async with store_session(self._store_id, self._engine) as conn:
            rows = (
                await conn.execute(
                    text("""
                        SELECT p.title, p.status, v.price FROM core.products p
                        LEFT JOIN core.variants v ON v.product_id = p.id
                        WHERE p.platform_id = :pid ORDER BY v.platform_id
                    """),
                    {"pid": ref.product_ref},
                )
            ).all()
        if not rows:
            return None
        prices = tuple(r.price for r in rows if r.price is not None)
        return BundleData(rows[0].title, rows[0].status, prices)

    async def delete_bundle(self, ref: BundleRef) -> None:
        async with store_session(self._store_id, self._engine) as conn:
            deleted = await conn.execute(
                text("DELETE FROM core.products WHERE platform_id = :pid AND :tag = ANY(tags)"),
                {"pid": ref.product_ref, "tag": BUNDLE_TAG},
            )
        if deleted.rowcount != 1:
            raise PlatformWriteError("demo bundle not found")


class DemoPlatform:
    """FAKE platform 'demo'. See the module docstring."""

    name = "demo"
    connectable = False  # no OAuth, no sync, no webhooks: its data is seeded locally

    def writer(self, store_id: UUID, engine: AsyncEngine) -> DemoWriter:
        return DemoWriter(store_id, engine)
