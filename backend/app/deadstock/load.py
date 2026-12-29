"""Read what the dead-stock decisions need, for one store (inside its store session).

This file only reads rows; app/deadstock/decisions.py (pure) decides. Per ACTIVE
product still in the store (dead stock is per product, intent §6 type 3):

  prices       every variant's current price (incl. VAT, as shown in the store)
  costs        every variant's current purchase cost (app/costs history at `now`),
               None where the variant has none: then the product has no cost
  stock        core.stock_levels.available summed over the tracked variants
  last sale    the last day of mart.daily_sales with units sold (any variant)
  first seen   core.products.platform_created_at (store-local day); if the platform
               gave none, the first day of its daily sales; else unknown
  units_30d    units sold in the last 30 days before today (for the bundle partner)
  season       the season the OWNER confirmed (app/seasons/load.py), None without
               one: a confirmed seasonal product out of its season is not dead stock;
               an LLM suggestion never hides a product (phase-3 review C-1)

Products tagged 'aiaxon-bundle' are left out: they are the bundles we made ourselves
(app/platforms/demo.py, shopify_write.py), never dead stock and never a bundle partner
(a bundle inside a bundle).

VAT is the rate in force today (core.vat_rates, app/money/vat.py), like a new price
would be charged. "Today" is the store's local date at `now`.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostPeriod, cost_on
from app.money.vat import rate_on
from app.platforms.demo import BUNDLE_TAG
from app.seasons.load import load_confirmed_seasons
from app.settings.store_settings import StoreSettings, load_settings
from app.stats.routes import vat_rates

PARTNER_WINDOW_DAYS = 30


@dataclass(frozen=True)
class ProductStock:
    product_id: UUID
    product_type: str
    prices: tuple[Decimal, ...]  # one per variant
    costs: tuple[Decimal | None, ...]  # one per variant, None = no cost
    stock: int
    last_sale_day: date | None
    first_seen_day: date | None
    units_30d: int
    season: str | None = None  # None: no confirmed season (treated as all year)


@dataclass(frozen=True)
class DeadStockData:
    today: date
    settings: StoreSettings
    vat_rate: Decimal
    products: list[ProductStock]


async def load_dead_stock(conn: AsyncConnection, now: datetime) -> DeadStockData:
    zone = ZoneInfo(await conn.scalar(text("SELECT timezone FROM core.stores")))
    today = now.astimezone(zone).date()

    periods = defaultdict(list)
    for row in await conn.execute(
        text("SELECT variant_id, cost, valid_from, valid_to FROM core.variant_costs")
    ):
        periods[row.variant_id].append(CostPeriod(row.cost, row.valid_from, row.valid_to))

    variants = defaultdict(list)
    for row in await conn.execute(
        text(
            "SELECT v.id, v.product_id, v.price, v.tracked,"
            " (SELECT sum(s.available) FROM core.stock_levels s WHERE s.variant_id = v.id)"
            " AS stock FROM core.variants v ORDER BY v.product_id, v.id"
        )
    ):
        variants[row.product_id].append(row)

    sales = {
        row.product_id: row
        for row in await conn.execute(
            text(
                "SELECT product_id, min(day) AS first_day,"
                " max(day) FILTER (WHERE units_sold > 0) AS last_sale,"
                " coalesce(sum(units_sold) FILTER (WHERE day >= :since), 0) AS units_30d"
                " FROM mart.daily_sales WHERE day < :today GROUP BY product_id"
            ),
            {"today": today, "since": today - timedelta(days=PARTNER_WINDOW_DAYS)},
        )
    }

    seasons = await load_confirmed_seasons(conn)
    products = []
    for row in await conn.execute(
        text(
            "SELECT id, product_type, platform_created_at FROM core.products"
            " WHERE status = 'ACTIVE' AND deleted_at IS NULL AND NOT (:bundle = ANY(tags))"
            " ORDER BY id"
        ),
        {"bundle": BUNDLE_TAG},
    ):
        its = variants.get(row.id, [])
        if not its:
            continue  # nothing to sell
        sold = sales.get(row.id)
        if row.platform_created_at is not None:
            first_seen = row.platform_created_at.astimezone(zone).date()
        else:
            first_seen = sold.first_day if sold is not None else None
        products.append(
            ProductStock(
                product_id=row.id,
                product_type=row.product_type,
                prices=tuple(v.price for v in its),
                costs=tuple(cost_on(now, periods[v.id]) for v in its),
                # Untracked variants have no count: they add nothing (unknown, not 0).
                stock=sum(int(v.stock or 0) for v in its if v.tracked),
                last_sale_day=None if sold is None else sold.last_sale,
                first_seen_day=first_seen,
                units_30d=0 if sold is None else int(sold.units_30d),
                season=seasons.get(row.id),
            )
        )

    return DeadStockData(
        today=today,
        settings=await load_settings(conn),
        vat_rate=rate_on(today, await vat_rates(conn)),
        products=products,
    )
