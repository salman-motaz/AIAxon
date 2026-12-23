"""Profit decisions (M-2.3, intent §6 type 2): "sold at a loss" and "thin margin".

Pure code: no database, network or clock (intent §14 rule 3). The input is the
Profit screen's own rows (app/profit/summary.py, loaded by app/profit/load.py), so a
decision always says what the screen says, with the same digits.

  flag "loss" -> reason "loss"         profit < 0
  flag "thin" -> reason "thin_margin"  margin under THIN_MARGIN (10%)
  anything else -> no decision. "no_cost" too: the Profit screen already asks for
  the cost, and a profit without a cost would be a guess (intent §7).
  Products deleted from the store, or lines with no product row: no decision,
  there is nothing the owner could change.

Claude's calls (not in the intent; change them here):
- Confidence (intent §5: levels, not a percentage) from the units sold in the period:
  5 or more -> high, 2-4 -> medium, 1 -> low. One sale may be a one-off price or
  discount; five sales at a loss is a pattern.
- Period: the last 30 full days (the Profit screen's default, Days.month).
- The explanation is in Hebrew: stores have no language setting yet, and Hebrew is
  the default language (intent §3).

The LLM only puts these numbers into words (ADR-0003). explanation_prompt() gives
it the numbers; allowed_numbers() is the list explain() checks its text against.
The product's title is NOT sent to the LLM: it is text the store controls (it could
carry instructions to the model), and its digits ("Pack of 12") would let a model
write "12 units" with a wrong meaning. The decision card shows the title itself.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.profit.summary import THIN_MARGIN, ProductProfit
from app.profit.text import margin_text, money_or_none, percent_text
from app.stats.routes import money_text

PERIOD_DAYS = 30

REASON_OF_FLAG = {"loss": "loss", "thin": "thin_margin"}


@dataclass(frozen=True)
class DecisionNumber:
    """One number of a decision, as stored in core.decisions.numbers (migration 0006)."""

    name: str  # lowercase letters and "_": the website's i18n key
    value: str  # a decimal string, written as shown: never a float
    unit: str  # 'ILS' | 'units' | 'days' | 'percent'


@dataclass(frozen=True)
class ProfitDecision:
    product_id: UUID
    reason: str  # 'loss' | 'thin_margin'
    numbers: tuple[DecisionNumber, ...]  # in reading order
    confidence: str  # 'low' | 'medium' | 'high'


def confidence_of(units: int) -> str:
    if units >= 5:
        return "high"
    if units >= 2:
        return "medium"
    return "low"


def numbers_of(row: ProductProfit, reason: str, days: int) -> tuple[DecisionNumber, ...]:
    """The numbers the owner reads, formatted exactly like the Profit screen."""
    numbers = [
        DecisionNumber("units_sold", str(row.units), "units"),
        DecisionNumber("revenue", money_text(row.revenue), "ILS"),  # as the screen
        DecisionNumber("total_cost", money_or_none(row.cost), "ILS"),
        DecisionNumber("profit", money_or_none(row.profit), "ILS"),
    ]
    # No revenue (given away for free) -> no margin: nothing to divide by, so the
    # number is left out instead of inventing one.
    if row.margin is not None:
        numbers.append(DecisionNumber("margin", margin_text(row.margin), "percent"))
    if reason == "thin_margin":
        numbers.append(DecisionNumber("thin_margin", percent_text(THIN_MARGIN), "percent"))
    numbers.append(DecisionNumber("period_days", str(days), "days"))
    return tuple(numbers)


def profit_decisions(rows: Sequence[ProductProfit], days: int) -> list[ProfitDecision]:
    """One decision per product sold at a loss or with a thin margin, in the rows' order."""
    decisions = []
    for row in rows:
        reason = REASON_OF_FLAG.get(row.flag)
        if reason is None or row.product_id is None or row.deleted:
            continue
        decisions.append(
            ProfitDecision(
                product_id=row.product_id,
                reason=reason,
                numbers=numbers_of(row, reason, days),
                confidence=confidence_of(row.units),
            )
        )
    return decisions


# ---- for the LLM ------------------------------------------------------------------

WHAT_IT_MEANS = {
    "loss": "The product was sold at a loss: each sale loses money. Suggest checking"
    " the selling price or the purchase cost.",
    "thin_margin": "The product's margin is thin: little is left after the purchase cost."
    " Suggest checking the selling price or the purchase cost.",
}


def facts(decision: ProfitDecision) -> dict:
    """The facts the LLM may use, as one JSON object (no product title, see above)."""
    return {
        "reason": decision.reason,
        "numbers": [{"name": n.name, "value": n.value, "unit": n.unit} for n in decision.numbers],
    }


def explanation_prompt(decision: ProfitDecision) -> str:
    # ensure_ascii=False: the block stays readable if a fact is ever Hebrew text.
    block = json.dumps(facts(decision), ensure_ascii=False)
    return (
        "Write 1-2 short sentences in Hebrew for the store owner about this product.\n"
        "Call it only 'the product' (המוצר): the owner sees its name above your text.\n"
        f"{WHAT_IT_MEANS[decision.reason]}\n"
        "Say that the owner decides.\n"
        "Rules:\n"
        "- Use ONLY the numbers in the facts below, exactly as written, with digits.\n"
        "- Never calculate, round or add a number. Never write a number as a word.\n"
        "- ILS amounts are shekels (₪); percent values are percentages.\n"
        "Facts:\n"
        f"```json\n{block}\n```"
    )


def allowed_numbers(decision: ProfitDecision) -> list[Decimal]:
    """The numbers the explanation may contain: the decision's own values only."""
    return [Decimal(n.value) for n in decision.numbers]
