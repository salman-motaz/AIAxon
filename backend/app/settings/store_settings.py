"""The settings the recommendations are computed with, and the lead time per product.

The defaults live here only (Claude's calls; the column defaults of migration 0013
repeat them). A store with no row uses them, so nothing has to be saved before the
first decision. Percents are percents ("15" = 15%), exact Decimals.

Works inside a store-session transaction that the caller opened (Row-Level Security).
"""

from dataclasses import asdict, dataclass, fields
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True)
class StoreSettings:
    default_lead_time_days: int = 7  # from ordering at the supplier to stock on the shelf
    cover_target_days: int = 14  # days of stock to have after the delivery arrives
    min_margin_percent: Decimal = Decimal("15")  # no discount or bundle goes below it
    dead_stock_days: int = 60  # no sale for this long, with stock = dead stock
    max_discount_percent: Decimal = Decimal("30")
    alerts_enabled: bool = True


# The column names are the field names.
COLUMNS = [field.name for field in fields(StoreSettings)]


async def load_settings(conn: AsyncConnection) -> StoreSettings:
    """This session's store's settings, or the defaults when it has saved none."""
    row = (
        (await conn.execute(text(f"SELECT {', '.join(COLUMNS)} FROM core.store_settings")))
        .mappings()
        .first()
    )
    return StoreSettings() if row is None else StoreSettings(**row)


async def save_settings(
    conn: AsyncConnection,
    store_id: UUID,
    settings: StoreSettings,
    account_id: UUID,
    now: datetime,
) -> None:
    values = ", ".join(f":{name}" for name in COLUMNS)
    updates = ", ".join(f"{name} = EXCLUDED.{name}" for name in COLUMNS)
    await conn.execute(
        text(
            f"INSERT INTO core.store_settings (store_id, {', '.join(COLUMNS)},"
            " updated_at, updated_by)"
            f" VALUES (:store, {values}, :now, :account)"
            f" ON CONFLICT (store_id) DO UPDATE SET {updates},"
            " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
        ),
        {**asdict(settings), "store": store_id, "now": now, "account": account_id},
    )


async def load_lead_times(conn: AsyncConnection) -> dict[UUID, int]:
    """product id -> its own supplier lead time. Products not in it use the default."""
    rows = await conn.execute(
        text("SELECT product_id, lead_time_days FROM core.product_lead_times")
    )
    return {row.product_id: row.lead_time_days for row in rows}
