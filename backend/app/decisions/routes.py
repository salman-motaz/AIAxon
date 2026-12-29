"""Decisions the owner sees and approves or rejects (F-0.7).

Code computes every decision and its numbers; here the owner only reads them
and says yes or no. Approving is the owner's permission: right after the approve
UPDATE succeeded, in the same request, the decision's action is created and, if it
changes the store, carried out (app/actions/executor.py, M-3.5). Reorder, profit and
promote decisions only "ask the owner": the owner does it and marks it done.

Every query runs inside store_session(store_id), so Row-Level Security lets it
see only this store's decisions. Before that, member_store_or_404 checks that
the logged-in account is a member of the store.

Error details are codes, not sentences: the website translates them (i18n).
"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.actions.executor import SHOWN_ERROR, SHOWN_STATUS, WriterFor, carry_out
from app.actions.writers import get_writer_for
from app.config import Settings, get_settings
from app.db import store_session
from app.stores.routes import Account, Engine, member_store_or_404
from app.usage.record import record_decision_click

router = APIRouter(prefix="/stores/{store_id}/decisions", tags=["decisions"])

Status = Literal["pending", "approved", "rejected"]

# The fields the website gets for each decision. `numbers` is an ordered list:
# [{"name": ..., "value": "<decimal string>", "unit": ...}, ...] (see migration 0006).
# product_id / reason (M-2.3): the product a decision is about and why ('loss',
# 'thin_margin'); NULL for decisions about no product. product_title is the product's
# title now (it may have been renamed since), NULL if there is no product.
# variant_id / variant_title (S-3.4): the variant a reorder decision is about.
# related_product_id / related_product_title (M-3.4): a bundle's partner product.
# All NULL when the decision has none. season_unknown (fix round 1): a reorder for a
# product with no season tag at all; the card says the season is not confirmed.
# action (M-3.5): what approving it did ({id, kind, status, error}), NULL if nothing.
# A run stuck for 10 minutes shows as needs_check / 'stuck' (app/actions/executor.py).
COLUMNS = (
    "d.id, d.type, d.numbers, d.explanation, d.confidence, d.status, d.created_at,"
    " d.decided_at, d.product_id, p.title AS product_title, d.reason,"
    " d.variant_id, v.title AS variant_title,"
    " d.related_product_id, rp.title AS related_product_title, d.season_unknown,"
    " CASE WHEN a.id IS NULL THEN NULL ELSE jsonb_build_object('id', a.id, 'kind', a.kind,"
    f" 'status', {SHOWN_STATUS}, 'error', {SHOWN_ERROR}) END AS action"
)
# LEFT JOIN: a decision without a product is still listed. RLS also covers
# core.products and core.variants, so only this store's titles can ever appear.
WITH_PRODUCT = (
    "LEFT JOIN core.products p ON p.id = d.product_id"
    " LEFT JOIN core.variants v ON v.id = d.variant_id"
    " LEFT JOIN core.products rp ON rp.id = d.related_product_id"
    " LEFT JOIN core.actions a ON a.decision_id = d.id"
)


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
            # The same transaction: an event exists only for a click that was saved.
            kind = "decision_approved" if new_status == "approved" else "decision_rejected"
            await record_decision_click(conn, account_id, decision_id, kind)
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
    store_id: UUID,
    decision_id: UUID,
    account_id: Account,
    engine: Engine,
    writer_for: Annotated[WriterFor, Depends(get_writer_for)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict:
    """Approve, then carry it out. A second approve is 409 in decide(), before any action.

    `action` in the answer: the action with its status ('done', 'failed' with an error
    such as executor_disabled, 'waiting_owner' ...), or None when nothing is to be done.
    """
    decision = await decide(store_id, decision_id, "approved", account_id, engine)
    decision["action"] = await carry_out(
        store_id, decision_id, account_id, engine, writer_for, datetime.now(UTC), settings
    )
    return decision


@router.post("/{decision_id}/reject")
async def reject_decision(
    store_id: UUID, decision_id: UUID, account_id: Account, engine: Engine
) -> dict:
    return await decide(store_id, decision_id, "rejected", account_id, engine)
