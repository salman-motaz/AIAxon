"""A bundle for dead stock (M-3.3): the dead product with one that sells, never at a loss.

Anti-goal it guards (intent §6 type 3b, §10 "calculation errors"): a bundle offer at or
under the combined cost plus the owner's minimum margin. "A bundle never sells at a loss":
the offer is never below the floor of the two costs together (the same floor as a
discount, app/deadstock/discount.py), and tests/test_bundle.py proves it on 1000 seeded
random cases.

  floor = (ca + cb) / (1 − m) × (1 + VAT), rounded UP to a whole shekel
  offer = max(floor, (Pa + Pb) × (1 − 0.15) rounded UP to a whole shekel)
  no suggestion when the offer is not below buying the two separately.

Rounding UP (review round 1, replaces the plan's "round down"): never more off than
the bundle discount allows, the same rule as a discount.

Example (intent): case cost 20 price 49 + charger cost 40 price 99, m 15% ->
floor 60 / 0.85 × 1.18 = 83.29 -> 84; 148 × 0.85 = 125.8 -> 126 -> offer 126.

The partner is a product that really sells (pick_partner), so the bundle moves the dead
one. A product with no cost is never a partner (intent §7: no cost, no guessing).
Pure code: no database.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.deadstock.discount import (
    check_cost,
    check_fraction_off,
    check_price,
    check_rates,
    profit_and_margin,
    whole_shekel_up,
)
from app.money.vat import money

BUNDLE_DISCOUNT = Decimal("0.15")
PARTNER_MIN_STOCK = 5
PARTNER_MIN_UNITS_30D = 5


@dataclass(frozen=True)
class BundleItem:
    product_id: Any
    price: Decimal  # incl. VAT
    cost: Decimal  # without VAT


@dataclass(frozen=True)
class BundleSuggestion:
    offer_price: Decimal  # incl. VAT, whole shekel
    floor: Decimal  # lowest bundle price that keeps the minimum margin, incl. VAT
    separate_price: Decimal  # Pa + Pb
    bundle_cost: Decimal  # ca + cb
    profit_after: Decimal  # offer without VAT − bundle cost
    margin_after: Decimal  # percent, one decimal


@dataclass(frozen=True)
class PartnerCandidate:
    product_id: Any
    product_type: str | None
    cost: Decimal | None  # None: cost unknown -> never a partner
    price: Decimal
    stock: int
    units_30d: int
    is_dead: bool


def bundle_floor(costs: Sequence[Decimal], vat_rate: Decimal, min_margin: Decimal) -> Decimal:
    """The floor of the costs together: [20, 40], 18%, 15% -> 84.00."""
    for cost in costs:
        check_cost(cost)
    check_rates(vat_rate, min_margin)
    total = sum(costs, Decimal("0"))
    return whole_shekel_up(total * (1 + vat_rate) / (1 - min_margin))


def suggest_bundle(
    dead: BundleItem,
    partner: BundleItem,
    vat_rate: Decimal,
    min_margin: Decimal,
    bundle_discount: Decimal = BUNDLE_DISCOUNT,
) -> BundleSuggestion | None:
    """The bundle offer, or None when no offer below the two prices keeps the margin."""
    check_price(dead.price)
    check_price(partner.price)
    check_fraction_off(bundle_discount)
    floor = bundle_floor([dead.cost, partner.cost], vat_rate, min_margin)
    separate = dead.price + partner.price
    offer = max(floor, whole_shekel_up(separate * (1 - bundle_discount)))
    if offer >= separate or offer <= 0:
        return None  # no real saving for the customer without breaking the margin
    cost = dead.cost + partner.cost
    profit, margin = profit_and_margin(offer, cost, vat_rate)
    return BundleSuggestion(
        offer_price=offer,
        floor=floor,
        separate_price=money(separate),
        bundle_cost=money(cost),
        profit_after=profit,
        margin_after=margin,
    )


def pick_partner(
    dead_product_id: Any,
    candidates: Iterable[PartnerCandidate],
    dead_product_type: str | None = None,
) -> PartnerCandidate | None:
    """The best product to bundle with the dead one, or None.

    A partner has a cost, at least 5 in stock, at least 5 units sold in 30 days, and is
    not dead itself. Prefer the dead product's own type (a case goes with a charger,
    not a garden hose), then the one that sells most; ties by product id, so the
    choice is the same every run. The dead product's type is taken from
    `dead_product_type`, or from its own row in `candidates` if it is there.
    """
    pool = list(candidates)
    if dead_product_type is None:
        own = next((c for c in pool if c.product_id == dead_product_id), None)
        dead_product_type = own.product_type if own is not None else None
    eligible = [
        c
        for c in pool
        if c.product_id != dead_product_id
        and c.cost is not None
        and c.stock >= PARTNER_MIN_STOCK
        and c.units_30d >= PARTNER_MIN_UNITS_30D
        and not c.is_dead
    ]
    if not eligible:
        return None

    def rank(c: PartnerCandidate) -> tuple[bool, int, str]:
        same_type = dead_product_type is not None and c.product_type == dead_product_type
        return (not same_type, -c.units_30d, str(c.product_id))

    return min(eligible, key=rank)
