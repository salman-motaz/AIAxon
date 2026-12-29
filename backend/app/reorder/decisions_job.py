"""The reorder decisions of one store, as a background job (S-3.4).

Runs in the worker every night after the forecast, and once after the store's first
history sync (app/worker.py). Same steps and rules as app/profit/decisions_job.py:

0. Seasons first: products that have no season row yet (new products, or a first
   sync whose season job has not run) get the LLM's suggestion now, through
   app/seasons/job.py (it never touches a row that exists). Without a season the
   guard has nothing to cap with, and "120 umbrellas at the end of winter" (intent
   §10) is exactly that case. If the LLM fails, the product stays without a season.
1. Read (one store session) -> the pure rules (app/reorder/decisions.py).
2. Explain outside any transaction, 3. write in one transaction
   (app/decisions/refresh.py).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.decisions.refresh import save_decisions
from app.llm.base import LLMProvider
from app.reorder.decisions import prompt_of, reorder_decisions
from app.reorder.load import load_reorder
from app.seasons.job import suggest_seasons


async def refresh_reorder_decisions(
    store_id: UUID, engine: AsyncEngine, llm: LLMProvider, now: datetime
) -> dict:
    """Create, refresh and remove this store's pending reorder decisions. Returns counts."""
    seasons = await suggest_seasons(store_id, engine, llm, now)
    async with store_session(store_id, engine) as conn:
        data = await load_reorder(conn, now)
    found = reorder_decisions(data)
    counts = await save_decisions(store_id, engine, llm, now, "reorder", found, prompt_of)
    counts["seasons_suggested"] = seasons["suggested"]
    return counts
