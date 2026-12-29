"""The promote decisions of one store, as a background job (M-4.1).

Runs in the worker every night at 03:00 UTC (after the forecast and types 1-3), and once
after the store's first history sync, when its first forecast is done (app/worker.py).
Same steps and rules as app/profit/decisions_job.py:
1. read (one store session) -> the pure rules (app/promote/pick.py);
2. explain outside any transaction; 3. write in one transaction
(app/decisions/refresh.py), one pending decision per product.

The explanation goes through the number check and the promise-word check (explain(),
app/llm/promise_words.py, as for every type): a text saying an ad "will earn" anything
is not shown (intent §10). Approving a promote decision only records "ask the owner"
(app/actions/plan.py): the system never runs an ad (intent §11, stage 0).
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.decisions.refresh import save_decisions
from app.llm.base import LLMProvider
from app.promote.load import load_promote
from app.promote.pick import promote_decisions, prompt_of


async def refresh_promote_decisions(
    store_id: UUID, engine: AsyncEngine, llm: LLMProvider, now: datetime
) -> dict:
    """Create, refresh and remove this store's pending promote decisions. Returns counts."""
    async with store_session(store_id, engine) as conn:
        data = await load_promote(conn, now)
    found = promote_decisions(data)
    return await save_decisions(store_id, engine, llm, now, "promote", found, prompt_of)
