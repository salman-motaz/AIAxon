"""Profit per product for the profit screen (M-2.2): margin, loss / thin-margin flags,
where each cost came from, and the totals of the period.

Pure code: no database, network or clock (intent §14 rule 3). The route loads the
rows, runs the M-2.1 engine (app/profit/profit.py) and passes its lines in here.
Amounts come back unrounded; they are rounded to 0.01 only when shown.

  margin = profit / revenue
  flag   = "no_cost"  some unit sold has no cost: no profit, ask for the cost (§7)
           "loss"     profit < 0
           "thin"     margin under THIN_MARGIN (or nothing earned at all)
           "ok"       otherwise

Revenue is what the customer paid, without VAT, after discounts (the engine's
LineProfit.revenue). Returns, shipping, payment fees and ad spend are NOT in this
profit: they belong to the full contribution margin (M-2.4).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from app.costs.costs import CostPeriod
from app.money.vat import VatRate
from app.profit.profit import LineProfit
from app.stats.summary import ProductRef, product_key

ZERO = Decimal("0")

# A margin under 10% is "thin". A fixed number for now (team decision); later it
# may become a setting the owner chooses.
THIN_MARGIN = Decimal("0.10")

# Worst first: the screen shows what needs the owner's attention at the top.
FLAG_ORDER = {"loss": 0, "thin": 1, "no_cost": 2, "ok": 3}


def margin_of(revenue: Decimal, profit: Decimal | None) -> Decimal | None:
    """profit / revenue: 14.15 / 99.15 = 0.1427... None without profit or revenue."""
    if profit is None or revenue <= 0:
        return None  # no cost -> no margin; nothing to divide by for a free line
    return profit / revenue


def flag_of(revenue: Decimal, profit: Decimal | None) -> str:
    if profit is None:
        return "no_cost"
    if profit < 0:
        return "loss"
    # profit < 10% × revenue is the same as margin < 10%, but with no division, so
    # the test is exact: 10.00 on 100.00 is not thin, 9.995 is (it would show "10.0%").
    # Revenue 0 (and so profit 0): nothing earned at all, also thin.
    if revenue <= 0 or profit < THIN_MARGIN * revenue:
        return "thin"
    return "ok"


# ---- Where a cost came from -------------------------------------------------------


@dataclass(frozen=True)
class SourcedCost:
    """One row of a variant's cost history and its source: 'store', 'manual', 'csv', 'invoice'."""

    period: CostPeriod
    source: str


def source_on(moment: datetime, history: Sequence[SourcedCost]) -> str | None:
    """The source of the cost in force at `moment`, or None if no cost covers it.

    The same rule as app.costs.costs.cost_on, so it names the cost the engine used.
    """
    for row in history:
        started = row.period.valid_from is None or row.period.valid_from <= moment
        not_ended = row.period.valid_to is None or moment < row.period.valid_to
        if started and not_ended:
            return row.source
    return None


# ---- Per product ------------------------------------------------------------------


@dataclass(frozen=True)
class SoldProfitLine:
    product: ProductRef  # which product the line belongs to (see app.stats.summary)
    sold_at: datetime  # the order's processed_at (UTC): picks the cost in force
    line: LineProfit  # the engine's result for the line


@dataclass(frozen=True)
class ProductProfit:
    product_id: UUID | None
    title: str
    deleted: bool
    units: int
    revenue: Decimal
    cost: Decimal | None  # None if any unit sold had no cost
    profit: Decimal | None  # None if any unit sold had no cost
    margin: Decimal | None
    flag: str
    units_without_cost: int
    cost_sources: tuple[str, ...]  # sources of the costs used, sorted, each once
    missing_variants: tuple[UUID, ...]  # variants sold without a cost: ask for these
    # The product's grouping key (app.stats.summary.product_key): finds the same
    # product's contribution margin (M-2.4). Not compared: it is a lookup aid only.
    key: tuple = field(default=(), compare=False)


@dataclass
class _Sums:
    """What is added up for one product while reading the lines."""

    first: ProductRef  # the first line seen gives the title (as in the stats screen)
    units: int = 0
    revenue: Decimal = ZERO
    cost: Decimal = ZERO
    units_without_cost: int = 0


def product_profits(
    lines: Iterable[SoldProfitLine], costs: Mapping[UUID, Sequence[SourcedCost]]
) -> list[ProductProfit]:
    """One row per product sold, worst flag first (loss, thin, no_cost, ok), then
    highest revenue, then title. `costs` is each variant's cost history."""
    sums: dict[tuple, _Sums] = {}
    sources: dict[tuple, set[str]] = {}
    missing: dict[tuple, list[UUID]] = {}

    for sold in lines:
        key = product_key(sold.product)  # same grouping as the stats screen
        if key not in sums:
            sums[key] = _Sums(sold.product)
            sources[key], missing[key] = set(), []
        row = sums[key]
        row.units += sold.line.quantity
        row.revenue += sold.line.revenue
        if sold.line.cost is None:
            row.units_without_cost += sold.line.quantity
            # Only variants the Costs screen can show are listed: a line without a
            # variant (deleted / custom item) or of a deleted product can never get a
            # cost there, so there is nothing to send the owner to for it.
            variant = sold.line.variant_id
            can_enter = variant is not None and not sold.product.deleted
            if can_enter and variant not in missing[key]:
                missing[key].append(variant)
        else:
            row.cost += sold.line.cost
            source = source_on(sold.sold_at, costs.get(sold.line.variant_id, []))
            if source is not None:
                sources[key].add(source)

    result = []
    for key, row in sums.items():
        if row.units_without_cost > 0:
            # Some units have no cost: a profit from the rest would be a guess.
            cost = profit = None
        else:
            cost, profit = row.cost, row.revenue - row.cost
        result.append(
            ProductProfit(
                product_id=row.first.product_id,
                title=row.first.title,
                deleted=row.first.deleted,
                units=row.units,
                revenue=row.revenue,
                cost=cost,
                profit=profit,
                margin=margin_of(row.revenue, profit),
                flag=flag_of(row.revenue, profit),
                units_without_cost=row.units_without_cost,
                cost_sources=tuple(sorted(sources[key])),
                missing_variants=tuple(missing[key]),
                key=key,
            )
        )
    return sorted(result, key=lambda r: (FLAG_ORDER[r.flag], -r.revenue, r.title))


# ---- Totals -----------------------------------------------------------------------


@dataclass(frozen=True)
class ProfitTotals:
    revenue: Decimal
    cost: Decimal | None  # None if any product has no cost
    profit: Decimal | None  # None if any product has no cost
    margin: Decimal | None
    flag: str
    products: int
    products_without_cost: int
    products_needing_cost: int  # of those, the ones the owner can still enter a cost for


def profit_totals(rows: Sequence[ProductProfit]) -> ProfitTotals:
    """All products together. One product without a cost -> no total profit: a sum of
    the others would look like the store's whole profit."""
    revenue = sum((r.revenue for r in rows), ZERO)
    without_cost = sum(1 for r in rows if r.flag == "no_cost")
    if without_cost:
        cost = profit = None
    else:
        cost = sum((r.cost for r in rows), ZERO)
        profit = revenue - cost
    # Nothing sold: nothing to warn about ("thin" would only confuse the owner).
    flag = flag_of(revenue, profit) if rows else "ok"
    return ProfitTotals(
        revenue=revenue,
        cost=cost,
        profit=profit,
        margin=margin_of(revenue, profit),
        flag=flag,
        products=len(rows),
        products_without_cost=without_cost,
        products_needing_cost=sum(1 for r in rows if r.missing_variants),
    )


# ---- VAT rates of the period ------------------------------------------------------


def rates_in_period(first: date, last: date, rates: Sequence[VatRate]) -> list[VatRate]:
    """The VAT rates in force on at least one day of [first, last], oldest first.

    Shown on the screen as the source of "without VAT". A rate is in force from its
    valid_from until the next rate starts.
    """
    ordered = sorted(rates, key=lambda r: r.valid_from)
    used = []
    for i, rate in enumerate(ordered):
        next_start = ordered[i + 1].valid_from if i + 1 < len(ordered) else None
        starts_in_time = rate.valid_from <= last
        still_in_force = next_start is None or next_start > first
        if starts_in_time and still_in_force:
            used.append(rate)
    return used
