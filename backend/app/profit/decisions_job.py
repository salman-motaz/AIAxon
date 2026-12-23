"""The profit decisions of one store, as a background job (M-2.3).

Runs in the worker every night (after the forecast) and once after a store's first
history sync (app/worker.py). Three steps:

1. Read (one store session): the Profit screen's own numbers for the last 30 days
   (app/profit/load.py), then the pure rules pick the decisions
   (app/profit/decisions.py).
2. Explain, OUTSIDE any transaction: an LLM call can take seconds, and a database
   transaction must not stay open (holding a connection) while we wait.
   Every text goes through explain()'s number check (ADR-0003). If the LLM fails or
   writes a number the code did not give it, the decision is saved WITHOUT an
   explanation: the owner still sees its numbers, never an invented one (intent §10).
3. Write (one store session, one transaction, so the owner never sees half a run):
   - a new decision                 -> inserted (pending)
   - a pending one that still holds -> same id, and it keeps its created_at (when it
                                       was first found), while its numbers, confidence
                                       and explanation are refreshed every night
   - a pending one that no longer holds (the owner fixed the price or cost) -> deleted.
     Only pending profit decisions: an approved or rejected one is the owner's
     history and is never touched.
   - the owner decided the same product + reason in the last 30 days -> skipped,
     so a rejected decision does not come back the next night (team decision).

Row-Level Security: both sessions are store_session(store_id), so every query sees
and changes only this store's rows.
"""

import json
import logging
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.llm.base import LLMError, LLMProvider
from app.llm.explain import InventedNumberError, explain
from app.profit.decisions import (
    PERIOD_DAYS,
    ProfitDecision,
    allowed_numbers,
    explanation_prompt,
    profit_decisions,
)
from app.profit.load import load_profit

log = logging.getLogger("aiaxon.profit")

# The owner said yes or no: the same question waits this long before it comes back.
REPEAT_AFTER = timedelta(days=30)


async def explanation_of(llm: LLMProvider, decision: ProfitDecision) -> str | None:
    """The checked explanation, or None if the LLM failed or invented a number."""
    try:
        return await explain(llm, explanation_prompt(decision), allowed_numbers(decision))
    except InventedNumberError as error:
        # The numbers only, never the text (it could be long, and is not shown anyway).
        log.warning("profit decision: explanation refused, invented %s", error.numbers)
    except LLMError as error:
        # The error's class only: a provider message could contain a key or a URL.
        log.warning("profit decision: LLM failed (%s)", type(error).__name__)
    except Exception as error:
        # Any other provider bug: no text, but the other decisions are still saved.
        log.warning("profit decision: LLM error (%s)", type(error).__name__)
    return None


async def refresh_profit_decisions(
    store_id: UUID, engine: AsyncEngine, llm: LLMProvider, now: datetime
) -> dict:
    """Create, refresh and remove this store's pending profit decisions. Returns counts."""
    # 1. Read.
    async with store_session(store_id, engine) as conn:
        data = await load_profit(conn, now, PERIOD_DAYS)
    found = profit_decisions(data.rows, PERIOD_DAYS)

    # 2. Explain (no transaction open).
    explanations = {}
    for decision in found:
        key = (decision.product_id, decision.reason)
        explanations[key] = await explanation_of(llm, decision)

    counts = {"created": 0, "updated": 0, "removed": 0, "skipped_recent": 0}
    counts["no_explanation"] = sum(1 for e in explanations.values() if e is None)

    # 3. Write.
    async with store_session(store_id, engine) as conn:
        pending = {
            (row.product_id, row.reason): row.id
            for row in await conn.execute(
                text(
                    "SELECT id, product_id, reason FROM core.decisions"
                    " WHERE type = 'profit' AND status = 'pending'"
                )
            )
        }
        recently_decided = {
            (row.product_id, row.reason)
            for row in await conn.execute(
                text(
                    "SELECT product_id, reason FROM core.decisions"
                    " WHERE type = 'profit' AND status <> 'pending' AND decided_at >= :since"
                ),
                {"since": now - REPEAT_AFTER},
            )
        }

        for decision in found:
            key = (decision.product_id, decision.reason)
            values = {
                # A JSON list keeps the reading order; values stay decimal strings.
                "numbers": json.dumps(
                    [{"name": n.name, "value": n.value, "unit": n.unit} for n in decision.numbers]
                ),
                "confidence": decision.confidence,
                "explanation": explanations[key],
            }
            if key in pending:
                result = await conn.execute(
                    text(
                        "UPDATE core.decisions SET numbers = CAST(:numbers AS jsonb),"
                        " confidence = :confidence, explanation = :explanation"
                        " WHERE id = :id AND status = 'pending'"
                    ),
                    {**values, "id": pending[key]},
                )
                counts["updated"] += result.rowcount  # 0 if it stopped being pending
            elif key in recently_decided:
                counts["skipped_recent"] += 1
            else:
                await conn.execute(
                    text(
                        "INSERT INTO core.decisions (store_id, type, product_id, reason,"
                        " numbers, confidence, explanation)"
                        " VALUES (:store, 'profit', :product, :reason,"
                        " CAST(:numbers AS jsonb), :confidence, :explanation)"
                    ),
                    {
                        **values,
                        "store": store_id,
                        "product": decision.product_id,
                        "reason": decision.reason,
                    },
                )
                counts["created"] += 1

        # Pending decisions whose condition no longer holds.
        still_true = {(d.product_id, d.reason) for d in found}
        stale = [decision_id for key, decision_id in pending.items() if key not in still_true]
        for decision_id in stale:
            result = await conn.execute(
                text(
                    "DELETE FROM core.decisions"
                    " WHERE id = :id AND type = 'profit' AND status = 'pending'"
                ),
                {"id": decision_id},
            )
            counts["removed"] += result.rowcount  # 0 if it stopped being pending
    return counts
