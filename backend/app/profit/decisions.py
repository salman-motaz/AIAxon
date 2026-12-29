"""Profit decisions (M-2.3, M-6.1, S-6.2, intent §6 type 2): "sold at a loss", "thin
margin", "stop selling" and "the supplier raised the price".

Pure code: no database, network or clock (intent §14 rule 3). The input is the
Profit screen's own rows (app/profit/summary.py, loaded by app/profit/load.py), so a
decision always says what the screen says, with the same digits.

  flag "loss" -> reason "loss"         profit < 0
  flag "thin" -> reason "thin_margin"  margin under THIN_MARGIN (10%)
  anything else -> no decision. "no_cost" too: the Profit screen already asks for
  the cost, and a profit without a cost would be a guess (intent §7).
  Products deleted from the store, or lines with no product row: no decision,
  there is nothing the owner could change.

  stop_selling (M-6.1)                 the full contribution margin (M-2.4,
                                       app/profit/contribution.py) is negative over the
                                       last 90 days, with 5 units sold or more, and
                                       EVERY part of it is known (cost, returns,
                                       restock, shipping, payment fees). A part not
                                       known -> no decision: a contribution without its
                                       fees would look better or worse than it is.
  One card per product: a product with "stop_selling" gets no "loss" or
  "thin_margin" card too (strongest_only): both say "this product does not pay";
  stop selling is the stronger one and counts everything. cost_rise (S-6.2) is about
  a cost change, not the margin, and is not affected.

  cost_rise (S-6.2)                    a variant's current purchase cost is 5% or more
                                       above the one before it (core.variant_costs
                                       history), and the change is 30 days old or less.
                                       No earlier cost -> no decision (nothing to
                                       compare with); no current price or cost -> none.

Claude's calls (not in the intent; change them here):
- Confidence (intent §5: levels, not a percentage) from the units sold in the period:
  5 or more -> high, 2-4 -> medium, 1 -> low. One sale may be a one-off price or
  discount; five sales at a loss is a pattern.
- cost_rise: 5% and 30 days; "the one before it" is the cost just before the current
  one (two changes in a week compare the last two). Several variants of a product
  rose: one card, with the biggest rise. Confidence "high": a cost on record, not an
  estimate from sales.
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
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from app.costs.costs import cost_text
from app.money.vat import without_vat
from app.profit.contribution import Contribution
from app.profit.summary import THIN_MARGIN, ProductProfit
from app.profit.text import margin_text, money_or_none, percent_text
from app.stats.routes import money_text

PERIOD_DAYS = 30
STOP_SELLING_DAYS = 90  # M-6.1: a season's worth, so one bad month is not enough
STOP_SELLING_MIN_UNITS = 5  # fewer may be a one-off price or a single return

COST_RISE_MIN = Decimal("0.05")  # S-6.2: at least 5% above the previous cost
COST_RISE_DAYS = 30  # an older change is no longer news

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
    reason: str  # 'loss' | 'thin_margin' | 'stop_selling' | 'cost_rise'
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


def stop_selling_decisions(
    rows: Sequence[ProductProfit], contributions: Mapping[tuple, Contribution], days: int
) -> list[ProfitDecision]:
    """One "stop selling" decision per product whose full contribution is negative
    (M-6.1), in the rows' order. `rows` and `contributions` come from one load_profit()
    of `days` days, so the contribution is found by the row's key."""
    decisions = []
    for row in rows:
        if row.product_id is None or row.deleted or row.units < STOP_SELLING_MIN_UNITS:
            continue
        found = contributions.get(row.key)
        # amount None: cost, restock or a refund not known; missing: shipping or fees
        # left out. Either way not every part is known: no decision, never a guess.
        if found is None or found.amount is None or found.missing:
            continue
        if found.amount >= 0:  # decided on the exact number, as the other flags
            continue
        numbers = (
            DecisionNumber("units_sold", str(row.units), "units"),
            DecisionNumber("revenue", money_text(found.revenue), "ILS"),
            DecisionNumber("contribution", money_or_none(found.amount), "ILS"),
            DecisionNumber("period_days", str(days), "days"),
        )
        decisions.append(
            ProfitDecision(
                product_id=row.product_id,
                reason="stop_selling",
                numbers=numbers,
                confidence=confidence_of(row.units),
            )
        )
    return decisions


@dataclass(frozen=True)
class CostChange:
    """One variant's current cost and the one before it (app/profit/load.py)."""

    product_id: UUID
    variant_id: UUID
    price: Decimal | None  # current selling price, VAT included
    old_cost: Decimal | None  # None: there was no earlier cost
    new_cost: Decimal | None
    changed_at: datetime  # when the current cost started


def cost_rise_decisions(
    changes: Sequence[CostChange], vat_rate: Decimal, now: datetime
) -> list[ProfitDecision]:
    """One "the supplier raised the price" decision per product (S-6.2), for its
    variant with the biggest rise. `vat_rate` is today's: price - VAT - new cost."""
    biggest: dict[UUID, tuple[Decimal, CostChange]] = {}
    for c in changes:
        if c.price is None or c.price <= 0 or c.new_cost is None:
            continue
        if c.old_cost is None or c.old_cost <= 0:  # nothing to compare with
            continue
        if now - c.changed_at > timedelta(days=COST_RISE_DAYS):
            continue
        rise = (c.new_cost - c.old_cost) / c.old_cost  # exact; rounded only to show
        if rise < COST_RISE_MIN:
            continue
        if c.product_id not in biggest or rise > biggest[c.product_id][0]:
            biggest[c.product_id] = (rise, c)
    decisions = []
    for product_id, (rise, c) in biggest.items():
        shown = (rise * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        numbers = (
            DecisionNumber("old_cost", cost_text(c.old_cost), "ILS"),
            DecisionNumber("new_cost", cost_text(c.new_cost), "ILS"),
            DecisionNumber("rise_percent", str(shown), "percent"),
            DecisionNumber("current_price", money_text(c.price), "ILS"),
            DecisionNumber(
                "profit_per_unit",
                money_or_none(without_vat(c.price, vat_rate) - c.new_cost),
                "ILS",
            ),
        )
        decisions.append(ProfitDecision(product_id, "cost_rise", numbers, "high"))
    return decisions


WEAKER_THAN_STOP_SELLING = ("loss", "thin_margin")


def strongest_only(
    profit: Sequence[ProfitDecision], stop_selling: Sequence[ProfitDecision]
) -> list[ProfitDecision]:
    """The loss / thin-margin decisions, without those of a product that has a
    stop-selling decision, then the stop-selling ones: one card per product."""
    stopped = {decision.product_id for decision in stop_selling}
    kept = [
        decision
        for decision in profit
        if not (decision.product_id in stopped and decision.reason in WEAKER_THAN_STOP_SELLING)
    ]
    return kept + list(stop_selling)


# ---- for the LLM ------------------------------------------------------------------

WHAT_IT_MEANS = {
    "loss": "The product was sold at a loss: each sale loses money. Suggest checking"
    " the selling price or the purchase cost.",
    "thin_margin": "The product's margin is thin: little is left after the purchase cost."
    " Suggest checking the selling price or the purchase cost.",
    "stop_selling": "After the purchase cost, returns, shipping and payment fees, the"
    " product's sales lost money. Suggest the owner may stop selling it, or change its"
    " price or cost.",
    "cost_rise": "The supplier's price (the purchase cost of one unit) went up. Suggest"
    " checking the selling price or talking to the supplier.",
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
