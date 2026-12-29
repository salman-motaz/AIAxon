"""Saving a purchase cost with its history (M-1.4).

Works inside a store-session transaction that the caller opened (Row-Level
Security), like app/sync/save.py. Used by the costs screen (manual, CSV) and by
the sync (the store's own cost field).
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection


async def set_cost(
    conn: AsyncConnection,
    store_id: UUID,
    variant_id: UUID,
    cost: Decimal,
    source: str,  # 'store' / 'manual' / 'csv' / 'invoice'
    account_id: UUID | None,  # who typed it; None for the store's cost field
    now: datetime,
) -> bool:
    """Make `cost` the variant's current cost. True if a history row was added.

    Same cost as now: nothing changes (no new row, even from another source).
    Otherwise the current row ends now and a new one starts. The first cost of a
    variant starts "from the start" (valid_from NULL), so it also covers earlier sales.
    """
    # Lock the variant row until the transaction ends: two saves of the same variant
    # at the same moment then run one after the other, not both "first".
    # The variant must be one this store's session can see. (A foreign key ignores
    # Row-Level Security, so without this check another store's variant id would be
    # accepted.) The routes already check it; this guards any future caller.
    found = await conn.scalar(
        text("SELECT 1 FROM core.variants WHERE id = :variant FOR UPDATE"),
        {"variant": variant_id},
    )
    if found is None:
        raise LookupError("variant not found in this store")
    current = (
        await conn.execute(
            text(
                "SELECT cost, valid_from FROM core.variant_costs"
                " WHERE variant_id = :variant AND valid_to IS NULL"
            ),
            {"variant": variant_id},
        )
    ).first()
    if current is not None and current.cost == cost:  # Decimal compares values: 85.0000 == 85.00
        return False
    # A sync passes the time it STARTED, which can be before a cost the owner typed
    # while it was running. The change then counts from the end of the current row,
    # so a row never ends before it starts and the history has no gap or overlap.
    if current is not None and current.valid_from is not None:
        now = max(now, current.valid_from)

    had_cost = await conn.scalar(
        text("SELECT EXISTS (SELECT 1 FROM core.variant_costs WHERE variant_id = :variant)"),
        {"variant": variant_id},
    )
    await conn.execute(
        text(
            "UPDATE core.variant_costs SET valid_to = :now"
            " WHERE variant_id = :variant AND valid_to IS NULL"
        ),
        {"variant": variant_id, "now": now},
    )
    await conn.execute(
        text("""
            INSERT INTO core.variant_costs (store_id, variant_id, cost, source, valid_from,
                entered_by)
            VALUES (:store, :variant, :cost, :source, :valid_from, :account)
        """),
        {
            "store": store_id,
            "variant": variant_id,
            "cost": cost,
            "source": source,
            "valid_from": now if had_cost else None,  # the first cost: from the start
            "account": account_id,
        },
    )
    return True
