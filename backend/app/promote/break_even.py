"""Ad break-even (M-4.2, intent §6 type 4): how many EXTRA sales pay for an ad budget
the owner typed. Pure code: no database, network or clock.

  exact_ratio   = budget / profit per unit, shown with 2 decimals (half up)
  units_needed  = budget / profit per unit, rounded UP to a whole sale
  profit starts = units_needed + 1 (the first sale after the ad is paid for)

Intent example: spend 100, profit 40 a unit -> 100 / 40 = 2.5 -> 3 extra sales to cover
the ad; profit starts from the 4th. 120 / 40 = 3 exactly -> 3, profit from the 4th.

units_needed is rounded up from the EXACT ratio, not from the 2-decimal one: 100 / 33.34
= 2.9994 is shown as "3.00" but still needs 3 sales (never fewer than what pays).

No budget (<= 0) or no profit per unit (<= 0) -> None, never "infinite sales": a product
that earns nothing per sale can never pay for an ad, and the screen says that.

It is arithmetic, not a forecast: nobody knows whether the ad brings those sales, and
the API always answers can_promise: false (intent §10 "promising outcomes we cannot
know").
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from app.costs.costs import CostError, parse_cost

# Claude's call: a small shop's single ad budget is far below a million shekels; a
# bigger number is surely a typo (and keeps every result short).
MAX_BUDGET = Decimal(1_000_000)
CENT = Decimal("0.01")


@dataclass(frozen=True)
class BreakEven:
    units_needed: int  # extra sales that pay for the budget
    exact_ratio: Decimal  # budget / profit per unit, 2 decimals
    profit_starts_at_unit: int  # units_needed + 1


def break_even(budget: Decimal, profit_per_unit: Decimal) -> BreakEven | None:
    if budget <= 0 or profit_per_unit <= 0:
        return None
    ratio = budget / profit_per_unit
    units = int(ratio.to_integral_value(rounding=ROUND_CEILING))
    return BreakEven(
        units_needed=units,
        exact_ratio=ratio.quantize(CENT, rounding=ROUND_HALF_UP),
        profit_starts_at_unit=units + 1,
    )


def parse_budget(typed: str) -> Decimal:
    """The budget the owner typed, with the purchase cost's rules (app/costs/costs.py:
    local digits, a decimal comma, at most 2 decimals, never negative), and then
    > 0 and < 1,000,000. Raises CostError with a code ('not_positive', 'too_large'...)."""
    budget = parse_cost(typed)
    if budget <= 0:
        raise CostError("not_positive")
    if budget >= MAX_BUDGET:
        raise CostError("too_large")
    return budget
