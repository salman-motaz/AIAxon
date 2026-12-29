"""Explain and save the decisions of one type for one store (types 1, 3 and 4).

The same three steps and rules as app/profit/decisions_job.py (read there why):
the caller has already READ (step 1). Here:

2. Explain, OUTSIDE any transaction (an LLM call can take seconds). Every text goes
   through explain()'s number check (ADR-0003) and promise-word check (intent §10);
   an LLM that fails, writes a number the code did not give it, or promises an
   outcome means no explanation, never an invented number or a promise.
3. Write in one store session and one transaction:
   - new                                  -> inserted (pending)
   - pending, still holds                 -> same id and created_at; reason, numbers,
                                             confidence, explanation, the bundle
                                             partner and season_unknown refreshed
   - pending, no longer holds             -> deleted (only pending ones of this type
                                             with a reason: a demo or older decision
                                             without one was not made here)
   - the owner decided the same key in the last 30 days -> skipped
The key is the subject, (product, variant), NOT the reason: a reorder per variant,
dead stock per product (variant None). A reason flip (reorder <-> reorder_capped,
discount <-> bundle) updates the pending row in place, and a subject the owner decided
in the last 30 days is skipped whatever the new reason.
"""

import json
import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import store_session
from app.decisions.found import FoundDecision, allowed_numbers
from app.llm.base import LLMError, LLMProvider
from app.llm.explain import InventedNumberError, PromiseWordsError, explain
from app.profit.decisions_job import REPEAT_AFTER

log = logging.getLogger("aiaxon.decisions")


async def explanation_of(llm: LLMProvider, prompt: str, decision: FoundDecision) -> str | None:
    """The checked explanation, or None if the LLM failed, invented a number, or wrote
    a promise (explain() checks both, for every type)."""
    try:
        return await explain(llm, prompt, allowed_numbers(decision))
    except InventedNumberError as error:
        log.warning("%s decision: explanation refused, invented %s", decision.type, error.numbers)
    except PromiseWordsError as error:
        # The matched words only, never the text.
        log.warning(
            "%s decision: explanation refused, promise words %s", decision.type, error.words
        )
    except LLMError as error:
        # The error's class only: a provider message could contain a key or a URL.
        log.warning("%s decision: LLM failed (%s)", decision.type, type(error).__name__)
    except Exception as error:
        log.warning("%s decision: LLM error (%s)", decision.type, type(error).__name__)
    return None


async def save_decisions(
    store_id: UUID,
    engine: AsyncEngine,
    llm: LLMProvider,
    now: datetime,
    type_: str,
    found: Sequence[FoundDecision],
    prompt_of: Callable[[FoundDecision], str],
) -> dict:
    """Explain `found` (all of type `type_`), then create / refresh / remove. Counts."""
    explanations = {}
    for decision in found:
        explanations[decision.key] = await explanation_of(llm, prompt_of(decision), decision)

    counts = {"created": 0, "updated": 0, "removed": 0, "skipped_recent": 0}
    counts["no_explanation"] = sum(1 for e in explanations.values() if e is None)

    async with store_session(store_id, engine) as conn:
        pending = {
            (row.product_id, row.variant_id): row.id
            for row in await conn.execute(
                text(
                    "SELECT id, product_id, variant_id FROM core.decisions"
                    " WHERE type = :type AND status = 'pending' AND reason IS NOT NULL"
                ),
                {"type": type_},
            )
        }
        recently_decided = {
            (row.product_id, row.variant_id)
            for row in await conn.execute(
                text(
                    "SELECT product_id, variant_id FROM core.decisions"
                    " WHERE type = :type AND status <> 'pending' AND decided_at >= :since"
                ),
                {"type": type_, "since": now - REPEAT_AFTER},
            )
        }

        for decision in found:
            values = {
                "numbers": json.dumps(
                    [{"name": n.name, "value": n.value, "unit": n.unit} for n in decision.numbers]
                ),
                "confidence": decision.confidence,
                "explanation": explanations[decision.key],
                "related": decision.related_product_id,
                "reason": decision.reason,
                "season_unknown": decision.season_unknown,
            }
            if decision.key in pending:
                result = await conn.execute(
                    text(
                        "UPDATE core.decisions SET numbers = CAST(:numbers AS jsonb),"
                        " confidence = :confidence, explanation = :explanation,"
                        " related_product_id = :related, reason = :reason,"
                        " season_unknown = :season_unknown"
                        " WHERE id = :id AND status = 'pending'"
                    ),
                    {**values, "id": pending[decision.key]},
                )
                counts["updated"] += result.rowcount  # 0 if it stopped being pending
            elif decision.key in recently_decided:
                counts["skipped_recent"] += 1
            else:
                await conn.execute(
                    text(
                        "INSERT INTO core.decisions (store_id, type, product_id, variant_id,"
                        " related_product_id, reason, numbers, confidence, explanation,"
                        " season_unknown)"
                        " VALUES (:store, :type, :product, :variant, :related, :reason,"
                        " CAST(:numbers AS jsonb), :confidence, :explanation, :season_unknown)"
                    ),
                    {
                        **values,
                        "store": store_id,
                        "type": type_,
                        "product": decision.product_id,
                        "variant": decision.variant_id,
                    },
                )
                counts["created"] += 1

        still_true = {d.key for d in found}
        for key, decision_id in pending.items():
            if key in still_true:
                continue
            result = await conn.execute(
                text(
                    "DELETE FROM core.decisions"
                    " WHERE id = :id AND type = :type AND status = 'pending'"
                ),
                {"id": decision_id, "type": type_},
            )
            counts["removed"] += result.rowcount
    return counts
