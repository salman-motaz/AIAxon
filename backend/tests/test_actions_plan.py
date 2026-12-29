"""What an approved decision does (M-3.5): app/actions/plan.py, pure.

Hand numbers from docs/prototype/plans/phase-3.md, Task 3.6:
- a discount on a variant at 117.00 (compare_at empty) with suggested price 84.00
  -> set price 84.00 and compare_at 117.00 (the old price, so Shopify shows "on sale");
- two variants of a product at 117.00 and 99.00 -> no discount action (prices differ).
"""

from decimal import Decimal
from uuid import uuid4

import pytest

from app.actions.plan import DecisionFacts, ProductRef, VariantRef, action_for


def variant(price: str, compare_at: str | None = None) -> VariantRef:
    return VariantRef(uuid4(), f"v-{uuid4()}", Decimal(price), compare_at and Decimal(compare_at))


def product(*variants: VariantRef, title: str = "מטריה") -> ProductRef:
    return ProductRef(uuid4(), f"p-{uuid4()}", title, tuple(variants))


def discount(p: ProductRef, current="117.00", suggested="84.00") -> DecisionFacts:
    numbers = {"current_price": Decimal(current), "suggested_price": Decimal(suggested)}
    return DecisionFacts(uuid4(), "dead_stock", "discount", numbers, p, None)


def test_discount_sets_the_suggested_price_and_the_old_price_as_compare_at():
    v = variant("117.00")
    p = product(v)

    planned = action_for(discount(p))

    assert planned is not None
    assert planned.kind == "discount"
    assert planned.planned["price"] == "84.00"
    assert planned.planned["compare_at_price"] == "117.00"
    assert planned.planned["expected_price"] == "117.00"
    assert planned.planned["product_platform_id"] == p.platform_id
    assert planned.planned["variants"] == [
        {"variant_id": str(v.variant_id), "platform_id": v.platform_id}
    ]


def test_every_variant_with_the_same_price_is_changed():
    a, b = variant("117.00"), variant("117.00")
    planned = action_for(discount(product(a, b)))
    assert [x["platform_id"] for x in planned.planned["variants"]] == [a.platform_id, b.platform_id]


def test_two_variants_with_different_prices_get_no_discount_action():
    # 117.00 and 99.00: one new price for both would not be "the same discount".
    assert action_for(discount(product(variant("117.00"), variant("99.00")))) is None


def test_a_price_that_changed_since_the_decision_gets_no_discount_action():
    # Our copy says 120.00 now, the decision was made at 117.00.
    assert action_for(discount(product(variant("120.00")))) is None


@pytest.mark.parametrize("suggested", ["117.00", "130.00", "0", "-1"])
def test_a_discount_must_lower_the_price_and_stay_positive(suggested):
    assert action_for(discount(product(variant("117.00")), suggested=suggested)) is None


def test_discount_without_its_numbers_or_product_is_not_planned():
    facts = DecisionFacts(uuid4(), "dead_stock", "discount", {}, product(variant("117.00")), None)
    assert action_for(facts) is None
    no_product = DecisionFacts(
        uuid4(), "dead_stock", "discount", discount(product(variant("1"))).numbers, None, None
    )
    assert action_for(no_product) is None
    assert action_for(discount(product())) is None  # a product without variants


def test_bundle_creates_one_product_at_the_bundle_price():
    a = product(variant("117.00"), title="מטריה")
    b = product(variant("39.90"), title="חולצת קיץ")
    facts = DecisionFacts(
        uuid4(), "dead_stock", "bundle", {"bundle_price": Decimal("126.00")}, a, b
    )

    planned = action_for(facts)

    assert planned.kind == "bundle"
    assert planned.planned["price"] == "126.00"
    assert planned.planned["title"] == "מטריה + חולצת קיץ"
    assert planned.planned["product_platform_ids"] == [a.platform_id, b.platform_id]
    assert planned.planned["product_titles"] == ["מטריה", "חולצת קיץ"]


def test_bundle_without_partner_or_price_is_not_planned():
    a, b = product(variant("1")), product(variant("1"))
    price = {"bundle_price": Decimal("126.00")}
    assert action_for(DecisionFacts(uuid4(), "dead_stock", "bundle", price, a, None)) is None
    assert action_for(DecisionFacts(uuid4(), "dead_stock", "bundle", {}, a, b)) is None
    zero = {"bundle_price": Decimal("0")}
    assert action_for(DecisionFacts(uuid4(), "dead_stock", "bundle", zero, a, b)) is None


@pytest.mark.parametrize(
    "type_, reason",
    [
        ("reorder", "reorder"),
        ("reorder", "reorder_capped"),
        ("reorder", None),
        ("profit", "loss"),
        ("profit", "thin_margin"),
        ("promote", "promote"),
    ],
)
def test_reorder_profit_and_promote_ask_the_owner(type_, reason):
    planned = action_for(DecisionFacts(uuid4(), type_, reason, {}, None, None))
    assert planned.kind == "ask_owner"
    assert planned.planned == {}


def test_a_dead_stock_decision_without_a_reason_does_nothing():
    # The demo rows of make seed-decisions have no reason: nothing to carry out.
    assert action_for(DecisionFacts(uuid4(), "dead_stock", None, {}, None, None)) is None
