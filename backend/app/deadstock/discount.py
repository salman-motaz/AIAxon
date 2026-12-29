"""A discount for dead stock (M-3.2): the lowest price that still makes sense.

Anti-goal it guards (intent §6 type 3a, §10 "calculation errors"): a discount that
sells under cost, or under the owner's minimum margin. The price never goes below the
floor, the lowest price at which the owner still earns his minimum margin:

  margin = profit / revenue without VAT       (the same as app/profit/summary.py)
  so     (net − cost) / net ≥ m   <=>   net ≥ cost / (1 − m)
  floor  = cost / (1 − m) × (1 + VAT), rounded UP to a whole shekel (never below)

  new price = max(floor, price × (1 − max discount) rounded UP to a whole shekel)
  no suggestion when the new price is less than MIN_USEFUL_DISCOUNT (5%) below
  today's price (then the bundle is the suggestion).

Rounding UP (review round 1, replaces the plan's "round down"): the owner's max
discount is a limit, so the price is never more than that far off: 117 at 30% ->
81.9 -> 82 (29.9% off), never 81 (30.8%).

Example (intent numbers): cost 60, VAT 18%, m 15% -> 60 / 0.85 × 1.18 = 83.29 -> 84;
price 117 with up to 30% off -> 81.9 -> 82 < 84 -> 84 (28.2% off).

Prices the owner sees include VAT. min_margin and max_discount are fractions
(0.15 = 15%); the caller converts the settings' percent. Pure code: no database.
"""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from app.money.vat import money

SHEKEL = Decimal("1")
TENTH = Decimal("0.1")
MAX_MIN_MARGIN = Decimal("0.9")  # the setting allows 0–90%
# Less than 5% off is not worth suggesting for dead stock: an owner would call a
# 0.6% "discount" pointless (Claude's call, review round 1).
MIN_USEFUL_DISCOUNT = Decimal("0.05")


@dataclass(frozen=True)
class DiscountSuggestion:
    new_price: Decimal  # incl. VAT, whole shekel, e.g. 84.00
    floor: Decimal  # the lowest price that keeps the minimum margin, incl. VAT
    discount_percent: Decimal  # off today's price, one decimal: 28.2
    profit_per_unit_after: Decimal  # new price without VAT − cost: 11.19
    margin_after: Decimal  # percent, one decimal: 15.7


def check_rates(vat_rate: Decimal, min_margin: Decimal) -> None:
    if not Decimal("0") <= vat_rate < 1:
        raise ValueError("vat_rate must be in [0, 1)")
    if not Decimal("0") <= min_margin <= MAX_MIN_MARGIN:
        raise ValueError("min_margin must be in [0, 0.9]")


def check_cost(cost: Decimal) -> None:
    if cost < 0:
        raise ValueError("cost must not be negative")


def check_price(price: Decimal) -> None:
    if price <= 0:
        raise ValueError("price must be positive")


def check_fraction_off(off: Decimal) -> None:
    if not Decimal("0") <= off < 1:
        raise ValueError("discount must be in [0, 1)")


def whole_shekel_up(value: Decimal) -> Decimal:
    return value.quantize(SHEKEL, rounding=ROUND_CEILING).quantize(Decimal("0.01"))


def percent(value: Decimal) -> Decimal:
    """0.15718… -> 15.7 (half up, one decimal)."""
    return (value * 100).quantize(TENTH, rounding=ROUND_HALF_UP)


def price_floor(cost: Decimal, vat_rate: Decimal, min_margin: Decimal) -> Decimal:
    """cost / (1 − m) × (1 + VAT), rounded UP to a whole shekel: 60, 18%, 15% -> 84.00."""
    check_cost(cost)
    check_rates(vat_rate, min_margin)
    # Multiply first, divide once: an exact result (85 × 1.18 / 0.85 = 118) stays
    # exact, so it is not pushed up a shekel by a rounding crumb.
    return whole_shekel_up(cost * (1 + vat_rate) / (1 - min_margin))


def profit_and_margin(gross: Decimal, cost: Decimal, vat_rate: Decimal) -> tuple[Decimal, Decimal]:
    """Profit per unit (0.01) and margin (percent, one decimal) at a price incl. VAT.

    Uses the exact net (gross / (1 + VAT)), the same number the floor guarantees, so
    the margin shown is never under the minimum the floor was built for.
    """
    net = gross / (1 + vat_rate)
    profit = net - cost
    return money(profit), percent(profit / net)


def suggest_discount(
    price: Decimal,
    cost: Decimal,
    vat_rate: Decimal,
    min_margin: Decimal,
    max_discount: Decimal,
) -> DiscountSuggestion | None:
    """The discounted price, or None when no discount keeps the minimum margin."""
    check_price(price)
    check_fraction_off(max_discount)
    floor = price_floor(cost, vat_rate, min_margin)
    new_price = max(floor, whole_shekel_up(price * (1 - max_discount)))
    if new_price <= 0 or price - new_price < MIN_USEFUL_DISCOUNT * price:
        # The floor leaves no room (or under 5%): a real discount would break the margin.
        return None
    profit, margin = profit_and_margin(new_price, cost, vat_rate)
    return DiscountSuggestion(
        new_price=new_price,
        floor=floor,
        discount_percent=percent((price - new_price) / price),
        profit_per_unit_after=profit,
        margin_after=margin,
    )
