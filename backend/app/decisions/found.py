"""A decision the code found, before it is explained and saved (types 1, 3 and 4).

Pure code: no database, network or clock. The reorder rules (app/reorder/decisions.py),
the dead-stock rules (app/deadstock/decisions.py) and the promote rules
(app/promote/pick.py) return FoundDecision, so
one writer (app/decisions/refresh.py) saves them the same way as the profit decisions.

The LLM only puts the numbers into words (ADR-0003): facts() is everything it gets,
allowed_numbers() is the list explain() checks its text against. No product or
partner title is sent: titles are text the store controls (they could carry
instructions to the model, and "Pack of 12" would let it write a wrong "12 units").
The decision card shows the titles itself.
"""

import json
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.profit.decisions import DecisionNumber


@dataclass(frozen=True)
class FoundDecision:
    type: str  # 'reorder' | 'dead_stock' | 'promote'
    product_id: UUID
    variant_id: UUID | None  # reorder: per variant; dead stock, promote: None (per product)
    related_product_id: UUID | None  # the bundle partner; None otherwise
    reason: str  # 'reorder' | 'reorder_capped' | 'discount' | 'bundle' | 'promote'
    numbers: tuple[DecisionNumber, ...]  # in reading order
    confidence: str  # 'low' | 'medium' | 'high'
    # Why a reorder is smaller ('season_ending' | 'falling'); None otherwise. Given to
    # the LLM so it never claims a season the product does not have.
    cap: str | None = None
    # A reorder for a product with no season tag at all: the guard could not check it.
    season_unknown: bool = False

    @property
    def key(self) -> tuple:
        """The subject: one pending decision per key and type (migration 0014's indexes).

        Not the reason: a reorder that turns capped, or a discount that turns into a
        bundle, is the same question about the same variant / product, so it keeps its
        card (and id) and the owner's "no" of the last 30 days still counts.
        """
        return (self.product_id, self.variant_id)


def facts(decision: FoundDecision) -> dict:
    found = {"reason": decision.reason}
    if decision.cap is not None:
        found["cap"] = decision.cap
    if decision.season_unknown:
        found["season_unknown"] = True
    found["numbers"] = [
        {"name": n.name, "value": n.value, "unit": n.unit} for n in decision.numbers
    ]
    return found


def explanation_prompt(decision: FoundDecision, meaning: str) -> str:
    """The same rules as the profit decisions' prompt (app/profit/decisions.py)."""
    block = json.dumps(facts(decision), ensure_ascii=False)
    return (
        "Write 1-2 short sentences in Hebrew for the store owner about this product.\n"
        "Call it only 'the product' (המוצר): the owner sees its name above your text.\n"
        f"{meaning}\n"
        "Say that the owner decides.\n"
        "Rules:\n"
        "- Use ONLY the numbers in the facts below, exactly as written, with digits.\n"
        "- Never calculate, round or add a number. Never write a number as a word.\n"
        "- ILS amounts are shekels (₪); percent values are percentages.\n"
        "Facts:\n"
        f"```json\n{block}\n```"
    )


def allowed_numbers(decision: FoundDecision) -> list[Decimal]:
    """The numbers the explanation may contain: the decision's own values only."""
    return [Decimal(n.value) for n in decision.numbers]


def plain(value: Decimal) -> str:
    """A decimal without trailing zeros: 15.00 -> "15", 12.50 -> "12.5" (never "1E+2")."""
    return f"{value.normalize():f}"
