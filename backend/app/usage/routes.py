"""The beta numbers of one store (S-4.3, M-5.4).

GET  /stores/{id}/usage/weekly     per ISO week: owners who approved, decisions approved / rejected
GET  /stores/{id}/usage/decisions  per type: approved, rejected, pending, accepted % of decided
POST /stores/{id}/usage/screen     the Decisions screen was opened (at most once an hour)

member_store_or_404 first, then every query in store_session (Row-Level Security).
The calculation is in app/usage/summary.py (pure).
"""

from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import text

from app.db import store_session
from app.stores.routes import Account, Engine, member_store_or_404
from app.usage.record import record_screen_opened
from app.usage.summary import Counts, decision_summary, weekly_summary

router = APIRouter(prefix="/stores/{store_id}/usage", tags=["usage"])


class Screen(BaseModel):
    screen: Literal["decisions"]  # the only screen we record


def counts_json(counts: Counts) -> dict:
    percent = counts.accepted_percent
    return {
        "approved": counts.approved,
        "rejected": counts.rejected,
        "pending": counts.pending,
        "accepted_percent": None if percent is None else str(percent),
    }


@router.get("/weekly")
async def weekly(store_id: UUID, account_id: Account, engine: Engine) -> dict:
    """Per ISO week (the store's time zone), newest first, from the usage events.

    Counts of the owners' clicks since events were first recorded, not proof that the
    decisions were right.
    """
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        timezone = await conn.scalar(text("SELECT timezone FROM core.stores"))
        rows = await conn.execute(
            text(
                "SELECT kind, account_id, at FROM core.usage_events"
                " WHERE kind IN ('decision_approved', 'decision_rejected')"
            )
        )
        events = [tuple(row) for row in rows]
    return {
        "timezone": timezone,
        "weeks": [
            {
                "week": week.week,
                "starts_on": week.starts_on.isoformat(),
                "owners_approved": week.owners_approved,
                "approved": week.approved,
                "rejected": week.rejected,
            }
            for week in weekly_summary(events, ZoneInfo(timezone))
        ],
    }


@router.get("/decisions")
async def decisions(store_id: UUID, account_id: Account, engine: Engine) -> dict:
    """Accepted / rejected / pending per type and in total (M-5.4).

    These are counts of the owner's clicks, not proof that the decisions were right.
    Read from the decisions' statuses as they are now; a pending decision that a nightly
    job removed, or a decision deleted with its product, is no longer counted.
    `demo`: a demo store's clicks may include sample ones made by scripts/seed_demo_store.py.
    """
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        platform = await conn.scalar(text("SELECT platform FROM core.stores"))
        rows = await conn.execute(text("SELECT type, status FROM core.decisions"))
        summary = decision_summary((row.type, row.status) for row in rows)
    return {
        "demo": platform == "demo",
        "types": [{"type": kind, **counts_json(c)} for kind, c in summary.types.items()],
        "total": counts_json(summary.total),
    }


@router.post("/screen")
async def screen_opened(store_id: UUID, body: Screen, account_id: Account, engine: Engine) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        return {"recorded": await record_screen_opened(conn, store_id, account_id)}
