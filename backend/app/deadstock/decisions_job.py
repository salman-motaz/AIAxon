"""The dead-stock decisions of one store, as a background job (M-3.4).

Runs in the worker every night after the forecast, and once after the store's first
history sync (app/worker.py). Same steps and rules as app/profit/decisions_job.py:
1. read (one store session) -> the pure rules (app/deadstock/decisions.py);
2. explain outside any transaction; 3. write in one transaction
(app/decisions/refresh.py). A product that turns from 'discount' to 'bundle' (the
owner raised the cost) loses its pending discount and gets a bundle.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.deadstock.decisions import dead_stock_decisions, prompt_of
from app.deadstock.load import load_dead_stock
from app.decisions.refresh import save_decisions
from app.llm.base import LLMProvider


async def refresh_dead_stock_decisions(
    store_id: UUID, engine: AsyncEngine, llm: LLMProvider, now: datetime
) -> dict:
    """Create, refresh and remove this store's pending dead-stock decisions. Returns counts."""
    async with store_session(store_id, engine) as conn:
        data = await load_dead_stock(conn, now)
    found = dead_stock_decisions(data)
    return await save_decisions(store_id, engine, llm, now, "dead_stock", found, prompt_of)
