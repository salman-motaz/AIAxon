"""What ONE delivery costs the owner (M-2.4): saving and reading its history.

Shopify knows what the customer paid for shipping, but not what the courier charges
the store, so the owner enters it (without VAT, store currency). It is a dated
setting with history, exactly like a variant's purchase cost (app/costs/save.py):
the first value counts "from the start" (valid_from NULL); a change ends the current
row and starts a new one, so past contribution margins never change.

Works inside a store-session transaction that the caller opened (Row-Level Security).
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import CostPeriod


async def set_shipping_cost(
    conn: AsyncConnection, store_id: UUID, cost: Decimal, account_id: UUID | None, now: datetime
) -> bool:
    """Make `cost` the store's current delivery cost. True if a history row was added.

    Same value as now: nothing changes. Otherwise the current row ends now and a new
    one starts; the first value of a store starts "from the start".
    """
    # Lock the store's row until the transaction ends: two saves at the same moment then
    # run one after the other, not both "first". The store must be the session's own
    # (RLS), so this also refuses any other store id.
    found = await conn.scalar(
        text("SELECT 1 FROM core.stores WHERE id = :store FOR UPDATE"), {"store": store_id}
    )
    if found is None:
        raise LookupError("store not found in this session")
    current = (
        await conn.execute(
            text("SELECT cost, valid_from FROM core.shipping_costs WHERE valid_to IS NULL")
        )
    ).first()
    if current is not None and current.cost == cost:  # Decimal compares values: 25.0000 == 25
        return False
    # A row never ends before it starts (same guard as set_cost).
    if current is not None and current.valid_from is not None:
        now = max(now, current.valid_from)

    had_cost = await conn.scalar(text("SELECT EXISTS (SELECT 1 FROM core.shipping_costs)"))
    await conn.execute(
        text("UPDATE core.shipping_costs SET valid_to = :now WHERE valid_to IS NULL"),
        {"now": now},
    )
    await conn.execute(
        text("""
            INSERT INTO core.shipping_costs (store_id, cost, valid_from, entered_by)
            VALUES (:store, :cost, :valid_from, :account)
        """),
        {
            "store": store_id,
            "cost": cost,
            "valid_from": now if had_cost else None,  # the first value: from the start
            "account": account_id,
        },
    )
    return True


async def shipping_cost_history(conn: AsyncConnection) -> list:
    """The store's delivery costs, newest first (RLS: this store's only).

    Each row has cost, valid_from, valid_to and created_at. The first value
    (valid_from NULL) goes last thanks to NULLS LAST.
    """
    rows = await conn.execute(
        text(
            "SELECT cost, valid_from, valid_to, created_at FROM core.shipping_costs"
            " ORDER BY valid_from DESC NULLS LAST, created_at DESC"
        )
    )
    return rows.all()


def shipping_periods(history: list) -> list[CostPeriod]:
    """The history as periods, so app.costs.costs.cost_on finds the value of a moment."""
    return [CostPeriod(row.cost, row.valid_from, row.valid_to) for row in history]
