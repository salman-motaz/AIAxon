"""Decisions the owner sees and approves or rejects (F-0.7).

Code computes every decision and its numbers; here the owner only reads them
and says yes or no. Carrying out an approved decision in the store, undo and
the change log come later (M-3.5).

Every query runs inside store_session(store_id), so Row-Level Security lets it
see only this store's decisions. Before that, member_store_or_404 checks that
the logged-in account is a member of the store.

Error details are codes, not sentences: the website translates them (i18n).
"""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(prefix="/stores/{store_id}/decisions", tags=["decisions"])

Status = Literal["pending", "approved", "rejected"]

# The fields the website gets for each decision. `numbers` is an ordered list:
# [{"name": ..., "value": "<decimal string>", "unit": ...}, ...] (see migration 0006).
# product_id / reason (M-2.3): the product a decision is about and why ('loss',
# 'thin_margin'); NULL for decisions about no product. product_title is the product's
# title now (it may have been renamed since), NULL if there is no product.
COLUMNS = (
    "d.id, d.type, d.numbers, d.explanation, d.confidence, d.status, d.created_at,"
    " d.decided_at, d.product_id, p.title AS product_title, d.reason"
)
# LEFT JOIN: a decision without a product is still listed. RLS also covers
# core.products, so only this store's product titles can ever appear.
WITH_PRODUCT = "LEFT JOIN core.products p ON p.id = d.product_id"


@router.get("")
async def list_decisions(
    store_id: UUID, account_id: Account, engine: Engine, status: Status | None = None
) -> list[dict]:
    """The store's decisions, newest first. `status` (optional) keeps only one status."""
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        rows = await conn.execute(
            text(
                f"SELECT {COLUMNS} FROM core.decisions d {WITH_PRODUCT}"
                " WHERE CAST(:status AS text) IS NULL OR d.status = :status"
                " ORDER BY d.created_at DESC, d.id"
            ),
            {"status": status},
        )
        return [dict(row) for row in rows.mappings()]


async def decide(
    store_id: UUID,
    decision_id: UUID,
    new_status: Status,
    account_id: UUID,
    engine: AsyncEngine,
) -> dict:
    """Move one pending decision to approved or rejected, and return it.

    One UPDATE that only matches a pending decision, so two clicks at the same
    time cannot both decide it: the second one finds no pending row. It sits in a
    WITH (a CTE) so the same statement can join the product's title to the answer.
    """
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        row = (
            (
                await conn.execute(
                    text(
                        "WITH d AS ("
                        "   UPDATE core.decisions"
                        "   SET status = :status, decided_at = now(), decided_by = :account"
                        "   WHERE id = :id AND status = 'pending'"
                        "   RETURNING *"
                        f") SELECT {COLUMNS} FROM d {WITH_PRODUCT}"
                    ),
                    {"status": new_status, "account": account_id, "id": decision_id},
                )
            )
            .mappings()
            .first()
        )
        if row:
            return dict(row)
        # Nothing changed. Either the decision is already decided, or it does not
        # exist in this store (another store's id is invisible here, so also 404).
        exists = await conn.scalar(
            text("SELECT 1 FROM core.decisions WHERE id = :id"), {"id": decision_id}
        )
    if exists:
        raise HTTPException(409, "decision_already_decided")
    raise HTTPException(404, "decision_not_found")


@router.post("/{decision_id}/approve")
async def approve_decision(
    store_id: UUID, decision_id: UUID, account_id: Account, engine: Engine
) -> dict:
    return await decide(store_id, decision_id, "approved", account_id, engine)


@router.post("/{decision_id}/reject")
async def reject_decision(
    store_id: UUID, decision_id: UUID, account_id: Account, engine: Engine
) -> dict:
    return await decide(store_id, decision_id, "rejected", account_id, engine)
