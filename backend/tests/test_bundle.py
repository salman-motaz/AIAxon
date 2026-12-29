"""Bundle for dead stock (M-3.3): a dead product with one that sells, never at a loss.

Pure code, no database. Hand numbers from docs/prototype/plans/phase-3.md, Task 3.3.
  floor = ceil to a whole shekel of (ca + cb) / (1 − m) × (1 + VAT)
  offer = max(floor, round UP to a shekel of (Pa + Pb) × (1 − 0.15))
  None when the offer would not be below buying the two separately.
Intent §6 type 3b: the offer is always above the combined cost plus the owner's
minimum margin. The seeded property test below proves it on 1000 random cases.
"""

import random
from decimal import ROUND_HALF_UP
from decimal import Decimal as D

import pytest

from app.deadstock.bundle import (
    BundleItem,
    BundleSuggestion,
    PartnerCandidate,
    bundle_floor,
    pick_partner,
    suggest_bundle,
)

VAT = D("0.18")
M = D("0.15")

CASE = BundleItem(product_id="case", price=D("49"), cost=D("20"))
CHARGER = BundleItem(product_id="charger", price=D("99"), cost=D("40"))


def test_floor_of_case_and_charger():
    # 20 + 40 = 60; 60 / 0.85 = 70.588… × 1.18 = 83.29… -> 84.
    assert bundle_floor([D("20"), D("40")], VAT, M) == D("84.00")


def test_intent_example_case_and_charger():
    # 49 + 99 = 148 × 0.85 = 125.8 -> UP to 126 ≥ floor 84 -> offer 126.
    # 126 replaces the plan's 125 (review round 1): rounding down gave more than 15% off;
    # never more off than allowed. 126 / 1.18 = 106.78 − 60 = 46.78; 46.78 / 106.78 = 43.8%.
    s = suggest_bundle(CASE, CHARGER, VAT, M)
    assert s == BundleSuggestion(
        offer_price=D("126.00"),
        floor=D("84.00"),
        separate_price=D("148.00"),
        bundle_cost=D("60.00"),
        profit_after=D("46.78"),
        margin_after=D("43.8"),
    )


def test_offer_stops_at_the_floor():
    # Costs 50 + 50 = 100 / 0.85 × 1.18 = 138.82 -> 139;
    # prices 80 + 80 = 160 × 0.85 = 136 < 139 -> 139.
    a = BundleItem(product_id="a", price=D("80"), cost=D("50"))
    b = BundleItem(product_id="b", price=D("80"), cost=D("50"))
    s = suggest_bundle(a, b, VAT, M)
    assert s is not None
    assert s.offer_price == D("139.00")


def test_no_bundle_when_the_floor_is_at_or_above_the_two_prices():
    # Costs 60 + 60 = 120 / 0.85 × 1.18 = 166.6 -> 167 ≥ 70 + 70 = 140 -> None.
    a = BundleItem(product_id="a", price=D("70"), cost=D("60"))
    b = BundleItem(product_id="b", price=D("70"), cost=D("60"))
    assert suggest_bundle(a, b, VAT, M) is None


def test_bundle_rejects_bad_inputs():
    with pytest.raises(ValueError):
        suggest_bundle(BundleItem("a", D("49"), D("-1")), CHARGER, VAT, M)
    with pytest.raises(ValueError):
        suggest_bundle(BundleItem("a", D("0"), D("20")), CHARGER, VAT, M)
    with pytest.raises(ValueError):
        suggest_bundle(CASE, CHARGER, VAT, D("0.95"))
    with pytest.raises(ValueError):
        suggest_bundle(CASE, CHARGER, D("1"), M)
    with pytest.raises(ValueError):
        suggest_bundle(CASE, CHARGER, VAT, M, bundle_discount=D("1"))


def _random_item(rng: random.Random, name: str) -> BundleItem:
    cost = D(rng.randint(100, 50000)) / 100  # 1.00 – 500.00
    factor = D(str(round(rng.uniform(0.5, 3.0), 4)))
    price = max((cost * factor).quantize(D("0.01"), rounding=ROUND_HALF_UP), D("0.01"))
    return BundleItem(product_id=name, price=price, cost=cost)


@pytest.mark.parametrize("vat", [D("0.18"), D("0.17")])
@pytest.mark.parametrize("m", [D("0"), D("0.05"), D("0.15"), D("0.3")])
def test_a_bundle_never_sells_at_a_loss(vat, m):
    rng = random.Random(2026)
    offers = 0
    for _ in range(1000):
        a, b = _random_item(rng, "a"), _random_item(rng, "b")
        cost = a.cost + b.cost
        floor = bundle_floor([a.cost, b.cost], vat, m)
        assert floor / (1 + vat) >= cost  # floor ≥ cost always (without VAT)
        s = suggest_bundle(a, b, vat, m)
        if s is None:
            continue
        offers += 1
        net = s.offer_price / (1 + vat)
        assert net - cost >= m * net  # at least the owner's minimum margin
        assert s.offer_price >= s.floor
        assert s.offer_price < s.separate_price
        assert s.separate_price - s.offer_price <= D("0.15") * s.separate_price  # never > 15% off
        assert s.profit_after >= 0
        assert s.margin_after >= m * 100
    assert offers > 100  # the check really ran on many offers


# ---- Picking the partner ------------------------------------------------------------


def cand(pid, ptype="phone", cost=D("10"), stock=10, units=10, dead=False, price=D("50")):
    return PartnerCandidate(
        product_id=pid,
        product_type=ptype,
        cost=cost,
        price=price,
        stock=stock,
        units_30d=units,
        is_dead=dead,
    )


def test_partner_prefers_same_type_then_most_units():
    dead = cand("dead", ptype="phone", units=0, dead=True)
    other_type_best_seller = cand("x", ptype="garden", units=100)
    same_type_small = cand("y", ptype="phone", units=6)
    same_type_big = cand("z", ptype="phone", units=20)
    picked = pick_partner("dead", [dead, other_type_best_seller, same_type_small, same_type_big])
    assert picked == same_type_big


def test_partner_falls_back_to_other_type_by_units():
    dead = cand("dead", ptype="phone", units=0, dead=True)
    picked = pick_partner(
        "dead", [dead, cand("a", ptype="garden", units=7), cand("b", ptype="toys", units=9)]
    )
    assert picked is not None and picked.product_id == "b"


def test_partner_must_have_cost_stock_sales_and_not_be_dead():
    dead = cand("dead", units=0, dead=True)
    rejected = [
        cand("no_cost", cost=None, units=50),
        cand("low_stock", stock=4, units=50),
        cand("few_sales", units=4),
        cand("also_dead", dead=True, units=50),
    ]
    assert pick_partner("dead", [dead, *rejected]) is None
    edge = cand("edge", stock=5, units=5)  # exactly 5 and 5 is enough
    assert pick_partner("dead", [dead, *rejected, edge]) == edge


def test_partner_is_never_the_dead_product_itself():
    me = cand("dead", units=50, dead=False)
    assert pick_partner("dead", [me]) is None


def test_partner_tie_breaks_by_product_id():
    dead = cand("dead", units=0, dead=True)
    picked = pick_partner("dead", [dead, cand("b"), cand("a"), cand("c")])
    assert picked is not None and picked.product_id == "a"


def test_partner_without_the_dead_product_in_the_list_uses_units_only():
    picked = pick_partner(
        "dead", [cand("a", ptype="phone", units=6), cand("b", ptype="toys", units=8)]
    )
    assert picked is not None and picked.product_id == "b"
