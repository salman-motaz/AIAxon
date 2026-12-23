"""Profit per product (intent §6 type 2), the pure part: no database, network or
clock (intent §14 rule 3), so every rule is tested with hand-calculated numbers.

  profit = selling price without VAT − purchase cost

Example from the intent: sold at 117.00 incl. 18% VAT -> 99.15 without VAT; bought
at 85 -> profit 14.15 per unit, not the 32 the owner might think.

- The selling price is what the customer really paid for the line, after
  discounts, without VAT (the same "net sales" definition as app.sales.totals).
- The cost is the one in force at the moment of the sale (cost history, intent §7),
  so a cost that changes later never rewrites past profit.
- No cost -> no profit (None), never 0 and never a guess (intent §7). An order with
  one line lacking a cost has no total profit: a partial sum would look like the
  whole order's profit.
- Money is Decimal, never float. Costs can have 4 decimals (NUMERIC 18,4): they are
  kept exact, the profit is not rounded.

Not here, on purpose: returns/refunds, shipping, payment fees and ad spend belong to
the full contribution margin (M-2.4). Margin % and loss / thin-margin flags are
M-2.2.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.costs.costs import CostPeriod, cost_on
from app.money.vat import without_vat
from app.sales.totals import LineAmounts, line_without_vat

ZERO = Decimal("0")


def unit_profit(
    price: Decimal, cost: Decimal, vat_rate: Decimal, taxes_included: bool = True
) -> Decimal:
    """Profit on one unit: 117.00 incl. 18% VAT, cost 85 -> 99.15 − 85 = 14.15.

    The intent's example, and a helper for later steps that start from a price
    (e.g. the lowest sensible discount price, M-3.2). It takes the VAT from the
    rate. Profit of real orders (order_profit) uses the VAT the platform charged
    instead, which can differ by 0.01 when the platform spreads rounding over lines.
    """
    price_without_vat = without_vat(price, vat_rate) if taxes_included else price
    return price_without_vat - cost


@dataclass(frozen=True)
class ProfitLine:
    variant_id: UUID | None  # None = variant deleted from the store / custom item: no cost
    quantity: int
    unit_price: Decimal  # before discounts; VAT inside if the order's taxes_included
    discount: Decimal  # all discounts on the line together
    tax: Decimal  # VAT on the line, as the platform computed it


@dataclass(frozen=True)
class ProfitOrder:
    processed_at: datetime  # the sale moment (UTC): picks the cost in force
    taxes_included: bool  # do the prices include VAT?
    vat_rate: (
        Decimal  # rate on the sale date; needed by the sales-report math, never changes profit
    )
    lines: tuple[ProfitLine, ...]


@dataclass(frozen=True)
class LineProfit:
    variant_id: UUID | None
    quantity: int
    revenue: Decimal  # what the customer paid for the line, without VAT, after discounts
    unit_cost: Decimal | None  # None = no cost known
    cost: Decimal | None  # unit_cost × quantity
    profit: Decimal | None  # revenue − cost


@dataclass(frozen=True)
class OrderProfit:
    lines: tuple[LineProfit, ...]
    revenue: Decimal  # all lines together
    cost: Decimal | None  # None if any line has no cost
    profit: Decimal | None  # None if any line has no cost
    missing_cost: tuple[UUID | None, ...]  # variants whose lines have no cost, each once


def line_profit(
    line: ProfitLine, order: ProfitOrder, costs: Mapping[UUID, Sequence[CostPeriod]]
) -> LineProfit:
    """Profit of one line, with the cost in force when the order was placed."""
    amounts = LineAmounts(line.quantity, line.unit_price, line.discount, line.tax)
    # Reuse the sales-report math, so profit and sales always agree on "revenue".
    # gross − discount comes out as exactly what the customer paid minus the VAT the
    # platform charged (or what was paid, when VAT is on top): the platform's own
    # tax, never one recomputed from the rate.
    gross, discount = line_without_vat(amounts, order.taxes_included, order.vat_rate)
    revenue = gross - discount

    unit_cost = None
    if line.variant_id is not None:  # a line without a variant can have no cost
        unit_cost = cost_on(order.processed_at, list(costs.get(line.variant_id, [])))
    if unit_cost is None:
        return LineProfit(line.variant_id, line.quantity, revenue, None, None, None)
    cost = unit_cost * line.quantity
    return LineProfit(line.variant_id, line.quantity, revenue, unit_cost, cost, revenue - cost)


def order_profit(order: ProfitOrder, costs: Mapping[UUID, Sequence[CostPeriod]]) -> OrderProfit:
    """Profit of one order. `costs` is each variant's cost history."""
    lines = tuple(line_profit(line, order, costs) for line in order.lines)
    revenue = sum((line.revenue for line in lines), ZERO)

    missing = []
    for line in lines:
        if line.cost is None and line.variant_id not in missing:
            missing.append(line.variant_id)
    if missing:
        # Never a partial total: it would look like the whole order's profit.
        return OrderProfit(lines, revenue, None, None, tuple(missing))

    cost = sum((line.cost for line in lines), ZERO)
    return OrderProfit(lines, revenue, cost, revenue - cost, ())


# ---- Profit per variant over many orders ----------------------------------------


@dataclass(frozen=True)
class VariantProfit:
    variant_id: UUID | None
    units: int
    revenue: Decimal
    cost: Decimal | None  # None if any unit sold had no cost
    profit: Decimal | None  # None if any unit sold had no cost
    units_without_cost: int  # how many units sold had no cost (so the owner knows why)


def profit_per_variant(
    orders: Iterable[ProfitOrder], costs: Mapping[UUID, Sequence[CostPeriod]]
) -> dict[UUID | None, VariantProfit]:
    """Units, revenue, cost and profit of each variant over the given orders.

    Lines without a variant (deleted from the store, or a custom item) are grouped
    under the key None. They never have a cost; a screen shows them as "deleted /
    custom items", not as one product.
    """
    units: dict[UUID | None, int] = {}
    revenue: dict[UUID | None, Decimal] = {}
    cost: dict[UUID | None, Decimal] = {}
    units_without_cost: dict[UUID | None, int] = {}

    for order in orders:
        for line in order_profit(order, costs).lines:
            key = line.variant_id
            units[key] = units.get(key, 0) + line.quantity
            revenue[key] = revenue.get(key, ZERO) + line.revenue
            cost.setdefault(key, ZERO)
            units_without_cost.setdefault(key, 0)
            if line.cost is None:
                units_without_cost[key] += line.quantity
            else:
                cost[key] += line.cost

    result = {}
    for key in units:
        if units_without_cost[key] > 0:
            # Some units have no cost: a total from the rest would be a guess.
            result[key] = VariantProfit(
                key, units[key], revenue[key], None, None, units_without_cost[key]
            )
        else:
            result[key] = VariantProfit(
                key, units[key], revenue[key], cost[key], revenue[key] - cost[key], 0
            )
    return result
