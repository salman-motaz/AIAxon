"""Read what type 4 needs, for one store (inside its store session: Row-Level Security).

This file only reads rows; app/promote/pick.py (pure) decides. Per ACTIVE product still
in the store (not our own bundles), on top of the dead-stock data (app/deadstock/load.py:
variant prices, current costs, last sale, first seen, units in 30 days, the season
the owner confirmed):

  stock        core.stock_levels.available summed over the TRACKED variants. Unknown
               (None) when no variant is tracked or a tracked variant has no stock row:
               "plenty of stock" can then not be said, so no promotion (never 0).
  daily rate   the sum over the variants of the mean of mart.forecasts.units for the
               28 days from today (the same rate as the reorder decisions). No forecast
               row for any variant -> None.
  history      per VARIANT (fix round 1): mart.daily_sales before today, one entry per
               day from the variant's first row: units, and "usable" (the store was
               open and this variant could be bought: the forecast's rule,
               app/forecast/job.py). A day with no row is not usable. pick.py judges
               the trend from them, so one sold-out size never hides a falling one.

Also the single-product reads of the promote routes: the price / cost of one product
(break-even, ad text) and its days for the before/during comparison.

"Today" is the store's local date at `now`. VAT is the rate in force today.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostPeriod, cost_on
from app.deadstock.load import load_dead_stock
from app.forecast.job import UNAVAILABLE
from app.forecast.simple import HORIZON_DAYS
from app.money.vat import rate_on
from app.promote.compare import DayRow
from app.reorder.load import store_today
from app.settings.store_settings import StoreSettings
from app.stats.routes import vat_rates

# A product-day is usable when the store was open and no variant was unavailable.
USABLE_DAY = "bool_and(NOT store_closed AND stock_status <> ALL(CAST(:unavailable AS text[])))"


@dataclass(frozen=True)
class VariantSales:
    """One variant's daily history (fix round 1: the trend is judged per variant)."""

    stock: int | None  # tracked stock now; None: untracked or no stock row
    units: tuple[int, ...]  # one per day, oldest first, the last is yesterday
    usable: tuple[bool, ...]  # the store was open and this variant could be bought


@dataclass(frozen=True)
class PromoteProduct:
    product_id: UUID
    prices: tuple[Decimal, ...]  # one per variant, incl. VAT
    costs: tuple[Decimal | None, ...]  # one per variant, None = no cost
    stock: int | None  # None: unknown
    daily_rate: Decimal | None  # None: no forecast
    variants: tuple[VariantSales, ...]  # those with daily sales rows
    season: str | None  # None: no season confirmed by the owner
    last_sale_day: date | None
    first_seen_day: date | None
    units_30d: int


@dataclass(frozen=True)
class PromoteData:
    today: date
    settings: StoreSettings
    vat_rate: Decimal
    products: list[PromoteProduct]


async def load_promote(conn: AsyncConnection, now: datetime) -> PromoteData:
    dead = await load_dead_stock(conn, now)  # prices, costs, sales, seasons, settings, VAT
    today = dead.today

    stock = {}
    for row in await conn.execute(
        text(
            "SELECT v.product_id,"
            " count(*) FILTER (WHERE v.tracked) AS tracked,"
            " count(*) FILTER (WHERE v.tracked AND s.available IS NULL) AS unknown,"
            " coalesce(sum(s.available) FILTER (WHERE v.tracked), 0) AS units"
            " FROM core.variants v LEFT JOIN"
            " (SELECT variant_id, sum(available) AS available FROM core.stock_levels"
            "  GROUP BY variant_id) s ON s.variant_id = v.id"
            " GROUP BY v.product_id"
        )
    ):
        known = row.tracked > 0 and row.unknown == 0
        stock[row.product_id] = int(row.units) if known else None

    rates = {
        row.product_id: Decimal(row.rate)
        for row in await conn.execute(
            text(
                "SELECT product_id, sum(rate) AS rate FROM"
                " (SELECT product_id, variant_id, avg(units) AS rate FROM mart.forecasts"
                "  WHERE day >= :today AND day < :end GROUP BY product_id, variant_id) f"
                " GROUP BY product_id"
            ),
            {"today": today, "end": today + timedelta(days=HORIZON_DAYS)},
        )
    }

    variant_stock = {
        row.id: (int(row.available) if row.tracked and row.available is not None else None)
        for row in await conn.execute(
            text(
                "SELECT v.id, v.tracked, (SELECT sum(s.available) FROM core.stock_levels s"
                " WHERE s.variant_id = v.id) AS available FROM core.variants v"
            )
        )
    }

    # product -> variant -> day -> (units, usable)
    days: dict[UUID, dict[UUID, dict[date, tuple[int, bool]]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for row in await conn.execute(
        text(
            "SELECT product_id, variant_id, day, units_sold, stock_status, store_closed"
            " FROM mart.daily_sales WHERE day < :today"
        ),
        {"today": today},
    ):
        usable = not row.store_closed and row.stock_status not in UNAVAILABLE
        days[row.product_id][row.variant_id][row.day] = (row.units_sold, usable)

    products = []
    for p in dead.products:
        variants = []
        for variant_id, history in sorted(days.get(p.product_id, {}).items()):
            units, usable = [], []
            day = min(history)
            while day < today:
                sold, ok = history.get(day, (0, False))
                units.append(sold)
                usable.append(ok)
                day += timedelta(days=1)
            variants.append(
                VariantSales(variant_stock.get(variant_id), tuple(units), tuple(usable))
            )
        products.append(
            PromoteProduct(
                product_id=p.product_id,
                prices=p.prices,
                costs=p.costs,
                stock=stock.get(p.product_id),
                daily_rate=rates.get(p.product_id),
                variants=tuple(variants),
                season=p.season,
                last_sale_day=p.last_sale_day,
                first_seen_day=p.first_seen_day,
                units_30d=p.units_30d,
            )
        )
    return PromoteData(
        today=today, settings=dead.settings, vat_rate=dead.vat_rate, products=products
    )


# ---- one product (the promote routes) ---------------------------------------------


@dataclass(frozen=True)
class ProductPrices:
    title: str
    variant_ids: tuple[UUID, ...]
    variant_titles: tuple[str, ...]
    prices: tuple[Decimal, ...]  # incl. VAT, one per variant
    compare_at: tuple[Decimal | None, ...]
    costs: tuple[Decimal | None, ...]  # at `now`; None = no cost
    vat_rate: Decimal  # in force today


async def load_product_prices(
    conn: AsyncConnection, product_id: UUID, now: datetime
) -> ProductPrices | None:
    """None when the product is not this store's (RLS hides it) or was deleted."""
    title = await conn.scalar(
        text("SELECT title FROM core.products WHERE id = :id AND deleted_at IS NULL"),
        {"id": product_id},
    )
    if title is None:
        return None
    variants = (
        await conn.execute(
            text(
                "SELECT id, title, price, compare_at_price FROM core.variants"
                " WHERE product_id = :id ORDER BY id"
            ),
            {"id": product_id},
        )
    ).all()
    if not variants:
        return None
    periods = defaultdict(list)
    for row in await conn.execute(
        text(
            "SELECT variant_id, cost, valid_from, valid_to FROM core.variant_costs"
            " WHERE variant_id = ANY(:ids)"
        ),
        {"ids": [v.id for v in variants]},
    ):
        periods[row.variant_id].append(CostPeriod(row.cost, row.valid_from, row.valid_to))
    today = await store_today(conn, now)
    return ProductPrices(
        title=title,
        variant_ids=tuple(v.id for v in variants),
        variant_titles=tuple(v.title for v in variants),
        prices=tuple(v.price for v in variants),
        compare_at=tuple(v.compare_at_price for v in variants),
        costs=tuple(cost_on(now, periods[v.id]) for v in variants),
        vat_rate=rate_on(today, await vat_rates(conn)),
    )


async def load_product_days(
    conn: AsyncConnection, product_id: UUID, first: date, last: date
) -> list[DayRow]:
    """The product's days from `first` to `last` (both included) that have rows."""
    rows = await conn.execute(
        text(
            "SELECT day, sum(units_sold) AS units, sum(net_sales) AS net_sales,"
            f" {USABLE_DAY} AS usable FROM mart.daily_sales"
            " WHERE product_id = :id AND day >= :first AND day <= :last GROUP BY day"
        ),
        {"id": product_id, "first": first, "last": last, "unavailable": list(UNAVAILABLE)},
    )
    return [DayRow(r.day, int(r.units), Decimal(r.net_sales), bool(r.usable)) for r in rows]
