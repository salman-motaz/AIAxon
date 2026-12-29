"""The change log and undo (M-3.5, M-3.6): GET /stores/{id}/actions, POST .../undo, .../done,
.../reconcile (read the store again when we could not tell what it has: needs_check).
The log also shows each discount's real impact so far (M-6.1).

Actions are created only by approving a decision (app/decisions/routes.py). Nothing
here can carry out a decision: undo only puts back a change already made, and "done"
only records that the owner did an ask-the-owner action themselves.

member_store_or_404 first, then every query in store_session (Row-Level Security).
Error details are codes (the website translates them).
"""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from app.actions.executor import (
    ActionRefused,
    WriterFor,
    executor_allowed,
    list_actions,
    load_store,
    mark_done,
    reconcile,
    undo,
)
from app.actions.impact_load import discount_impacts
from app.actions.writers import get_writer_for
from app.config import Settings, get_settings
from app.db import store_session
from app.stats.routes import Now
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(prefix="/stores/{store_id}/actions", tags=["actions"])

Writers = Annotated[WriterFor, Depends(get_writer_for)]
AppSettings = Annotated[Settings, Depends(get_settings)]


@router.get("")
async def actions_log(store_id: UUID, account_id: Account, engine: Engine, now: Now) -> list[dict]:
    """Every action of the store, newest first, with its steps. A discount that was
    made also gets its real impact so far (M-6.1, an estimate: app/actions/impact.py);
    every other action has impact null."""
    await member_store_or_404(account_id, store_id, engine)
    actions = await list_actions(engine, store_id)
    async with store_session(store_id, engine) as conn:
        impacts = await discount_impacts(conn, actions, now)
    return [{**action, "impact": impacts.get(action["id"])} for action in actions]


async def store_writer(store_id: UUID, engine, writer_for: WriterFor, settings: Settings):
    store = await load_store(store_id, engine)
    if not executor_allowed(store, settings):
        return None
    try:
        return writer_for(store, engine)
    except Exception:
        return None  # the call refuses with platform_unavailable, nothing written


@router.post("/{action_id}/undo")
async def undo_action(
    store_id: UUID,
    action_id: UUID,
    account_id: Account,
    engine: Engine,
    writer_for: Writers,
    settings: AppSettings,
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    writer = await store_writer(store_id, engine, writer_for, settings)
    try:
        return await undo(
            store_id, action_id, account_id, engine, writer, datetime.now(UTC), settings
        )
    except ActionRefused as refused:
        raise HTTPException(refused.status, refused.code) from None


@router.post("/{action_id}/reconcile")
async def reconcile_action(
    store_id: UUID,
    action_id: UUID,
    account_id: Account,
    engine: Engine,
    writer_for: Writers,
    settings: AppSettings,
) -> dict:
    """For a needs_check (or stuck) action only: read the store and settle it. Writes only to
    finish an undo or roll back an unfinished change, never over a value someone else set."""
    await member_store_or_404(account_id, store_id, engine)
    writer = await store_writer(store_id, engine, writer_for, settings)
    try:
        return await reconcile(
            store_id, action_id, account_id, engine, writer, datetime.now(UTC), settings
        )
    except ActionRefused as refused:
        raise HTTPException(refused.status, refused.code) from None


@router.post("/{action_id}/done")
async def owner_did_it(
    store_id: UUID, action_id: UUID, account_id: Account, engine: Engine
) -> dict:
    """The owner says they did an ask-the-owner action (ordered the stock, ...)."""
    await member_store_or_404(account_id, store_id, engine)
    try:
        return await mark_done(store_id, action_id, account_id, engine, datetime.now(UTC))
    except ActionRefused as refused:
        raise HTTPException(refused.status, refused.code) from None
