"""What an approved decision does (M-3.5). Pure code: no database, network or clock.

    dead_stock 'discount' -> 'discount': every variant gets the suggested price, and
                             compare_at = the old price (Shopify shows "on sale")
    dead_stock 'bundle'   -> 'bundle': one new product with both, at the bundle price
    reorder / profit / promote -> 'ask_owner': we never order stock, stop a product or
                             buy ads for the owner; the owner does it and says so

None = nothing to do in the store (the approval is still recorded). It is returned
when what the decision was computed on no longer holds, so a change is never made
on a guess:
- variants with different prices (one new price would not be the same discount);
- a variant whose price in our copy is no longer the decision's current price;
- a "discount" that does not lower the price, or a price that is not positive;
- missing numbers, product or bundle partner.
The executor checks the prices again on the platform itself before it writes.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

ASK_OWNER_TYPES = ("reorder", "profit", "promote")


@dataclass(frozen=True)
class VariantRef:
    """A variant in our copy: our id, the platform's id and the price we last saw."""

    variant_id: UUID
    platform_id: str
    price: Decimal
    compare_at_price: Decimal | None


@dataclass(frozen=True)
class ProductRef:
    product_id: UUID
    platform_id: str
    title: str
    variants: tuple[VariantRef, ...]


@dataclass(frozen=True)
class DecisionFacts:
    decision_id: UUID
    type: str
    reason: str | None
    numbers: dict[str, Decimal]  # the decision's numbers by name
    product: ProductRef | None
    related: ProductRef | None  # the bundle partner


@dataclass(frozen=True)
class PlannedAction:
    """kind + the exact target, saved as core.actions.planned (JSON, decimal strings)."""

    kind: str
    planned: dict[str, Any] = field(default_factory=dict)


def money(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.01")))


def plan_discount(facts: DecisionFacts) -> PlannedAction | None:
    p = facts.product
    current = facts.numbers.get("current_price")
    suggested = facts.numbers.get("suggested_price")
    if p is None or not p.variants or current is None or suggested is None:
        return None
    if not (Decimal(0) < suggested < current):
        return None
    if any(v.price != current for v in p.variants):
        return None  # prices differ, or changed since the decision
    return PlannedAction(
        "discount",
        {
            "product_id": str(p.product_id),
            "product_platform_id": p.platform_id,
            "expected_price": money(current),
            "price": money(suggested),
            "compare_at_price": money(current),
            "variants": [
                {"variant_id": str(v.variant_id), "platform_id": v.platform_id} for v in p.variants
            ],
        },
    )


def plan_bundle(facts: DecisionFacts) -> PlannedAction | None:
    a, b = facts.product, facts.related
    price = facts.numbers.get("bundle_price")
    if a is None or b is None or price is None or price <= 0:
        return None
    return PlannedAction(
        "bundle",
        {
            "title": f"{a.title} + {b.title}",
            "price": money(price),
            "product_ids": [str(a.product_id), str(b.product_id)],
            "product_platform_ids": [a.platform_id, b.platform_id],
            "product_titles": [a.title, b.title],
        },
    )


def action_for(facts: DecisionFacts) -> PlannedAction | None:
    if facts.type in ASK_OWNER_TYPES:
        return PlannedAction("ask_owner")
    if facts.type == "dead_stock" and facts.reason == "discount":
        return plan_discount(facts)
    if facts.type == "dead_stock" and facts.reason == "bundle":
        return plan_bundle(facts)
    return None
