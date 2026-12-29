"""Suggest a season for every product of one store that has none (S-3.1).

Where it runs (phase-3 review I-2: one place per trigger, never two at once after the
first sync):
  - inside the reorder decisions job (app/reorder/decisions_job.py), before the guard:
    after the first sync (the forecast job queues it) and every night, for new products;
  - when the owner presses "Suggest seasons" (suggest_seasons_store in app/worker.py).
The first sync no longer queues suggest_seasons_store itself.

It reads the products, asks the LLM outside any transaction, and saves each answer at
once, so a run that stops half way keeps what it has. A product with a tag is never
touched: not the owner's choice, not an earlier suggestion.

Quota: the run stops at the FIRST error (a 429 "too many requests" would only repeat);
the next run continues with the products still missing. Every answer is recorded with
the time (core.product_seasons.suggest_attempted_at, migration 0018); a product the
model could not place ("unknown" or an invalid answer) is a row with no season, asked
again at most once every RETRY_AFTER (7 days).
"""

import logging
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.llm.base import LLMProvider
from app.seasons.suggest import suggest_season

log = logging.getLogger("aiaxon.seasons")

RETRY_AFTER = timedelta(days=7)


async def suggest_seasons(
    store_id: UUID, engine: AsyncEngine, llm: LLMProvider, now: datetime
) -> dict:
    async with store_session(store_id, engine) as conn:
        products = (
            await conn.execute(
                text(
                    "SELECT p.id, p.title, p.product_type FROM core.products p"
                    " LEFT JOIN core.product_seasons s ON s.product_id = p.id"
                    " WHERE p.deleted_at IS NULL"
                    " AND (s.product_id IS NULL OR (s.season IS NULL AND"
                    " (s.suggest_attempted_at IS NULL OR s.suggest_attempted_at <= :retry)))"
                    " ORDER BY p.title, p.id"
                ),
                {"retry": now - RETRY_AFTER},
            )
        ).all()

    counts = {"suggested": 0, "no_answer": 0, "failed": 0}
    for product in products:
        try:
            season = await suggest_season(llm, product.title, product.product_type)
        except Exception as error:
            # The class only: a provider message could contain a key or a URL.
            log.warning("season suggestion: LLM failed (%s), run stopped", type(error).__name__)
            counts["failed"] += 1
            break
        async with store_session(store_id, engine) as conn:
            # A new row, or the "no answer" row of an earlier attempt; never a row that
            # has a season (the owner's, or an earlier suggestion).
            saved = await conn.execute(
                text(
                    "INSERT INTO core.product_seasons (store_id, product_id, season, source,"
                    " status, suggested_season, suggest_attempted_at)"
                    " VALUES (:store, :product, :season, 'llm', 'suggested', :season, :now)"
                    " ON CONFLICT (store_id, product_id) DO UPDATE SET"
                    " season = EXCLUDED.season, suggested_season = EXCLUDED.suggested_season,"
                    " suggest_attempted_at = EXCLUDED.suggest_attempted_at"
                    " WHERE core.product_seasons.season IS NULL"
                ),
                {"store": store_id, "product": product.id, "season": season, "now": now},
            )
        if season is None:
            counts["no_answer"] += 1
        else:
            counts["suggested"] += saved.rowcount
    return counts
