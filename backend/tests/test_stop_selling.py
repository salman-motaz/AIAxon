"""Products to stop selling (M-6.1), the pure part: a product whose full contribution
margin (M-2.4) is negative over the last 90 days, with at least 5 units sold, and
only when every part of the contribution is known (no guessing, intent §7).

No database, network or clock. The order set is written as M-2.1 engine lines (as in
tests/test_contribution.py) and goes through the real contribution code, so the
numbers below are the contribution code's, checked by hand.

The hand-calculated order set ("Bag", VAT 18% inside the prices, one delivery costs
the owner 20.00, the customer pays no shipping):
  5 orders, each 1 bag at 59.00 incl. VAT 9.00 -> revenue 50.00, purchase cost 40.00,
  shipping 0.00 charged − 20.00 delivery = −20.00, payment fees 1.50.
  One order: 50.00 − 40.00 − 20.00 − 1.50 = −11.50.
  Five orders: revenue 250.00, contribution 5 × −11.50 = −57.50.
  The simple profit is 250.00 − 200.00 = +50.00 (20%: "ok", no loss card): only the
  full contribution shows that each sale loses money.
"""

from dataclasses import replace
from decimal import Decimal as D
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url
from app.llm.explain import explain
from app.llm.fake import DraftLLM
from app.profit.contribution import product_contributions
from app.profit.decisions import (
    STOP_SELLING_DAYS,
    ProfitDecision,
    allowed_numbers,
    explanation_prompt,
    profit_decisions,
    stop_selling_decisions,
    strongest_only,
)
from app.profit.decisions_job import refresh_profit_decisions
from app.stats.summary import ProductRef, product_key
from tests.test_contribution import line, order, sold
from tests.test_profit_api import ContributionRows
from tests.test_profit_decisions import row
from tests.test_profit_decisions_job import add_decision, decisions
from tests.test_stats_api import NOW

BAG = ProductRef(uuid4(), "gid://shopify/Product/7", "Bag", False)


def bag_orders(count=5, fees="1.50", delivery="20", shipping_lines=1, unit_cost="40"):
    """`count` orders of one bag each (see the module docstring)."""
    return [
        order(
            [line(BAG, sold(1, "50.00", unit_cost))],
            shipping="0",
            shipping_tax="0",
            shipping_lines=shipping_lines,
            fees=fees,
            delivery=delivery,
        )
        for _ in range(count)
    ]


def bag_row(units=5, revenue="250.00", cost="200", **kw):
    """The Profit screen's row of the bag, with the key that finds its contribution."""
    return replace(
        row(revenue, cost, units=units, product_id=BAG.product_id, **kw), key=product_key(BAG)
    )


def as_tuples(decision):
    return [(n.name, n.value, n.unit) for n in decision.numbers]


def test_a_negative_contribution_with_5_units_is_a_stop_selling_decision():
    contributions = product_contributions(bag_orders())
    assert contributions[product_key(BAG)].amount == D("-57.50")  # 5 × −11.50

    (decision,) = stop_selling_decisions([bag_row()], contributions, STOP_SELLING_DAYS)

    assert decision.product_id == BAG.product_id
    assert decision.reason == "stop_selling"
    assert as_tuples(decision) == [
        ("units_sold", "5", "units"),
        ("revenue", "250.00", "ILS"),
        ("contribution", "-57.50", "ILS"),
        ("period_days", "90", "days"),
    ]
    assert decision.confidence == "high"  # 5 units or more
    # The simple profit is +50.00 (20%): no loss card from the old rule.
    assert profit_decisions([bag_row()], 30) == []


def test_4_units_are_too_few():
    # 4 orders: contribution 4 × −11.50 = −46.00, but under 5 units: maybe a one-off.
    contributions = product_contributions(bag_orders(count=4))
    assert contributions[product_key(BAG)].amount == D("-46.00")
    rows = [bag_row(units=4, revenue="200.00", cost="160")]
    assert stop_selling_decisions(rows, contributions, 90) == []


def test_unknown_payment_fees_mean_no_decision_never_a_guess():
    # Fees not known (bank transfer): the contribution leaves them out and says so in
    # `missing`. A part unknown -> no decision, even though it already looks negative.
    contributions = product_contributions(bag_orders(fees=None))
    assert contributions[product_key(BAG)].missing == ("payment_fees",)
    assert stop_selling_decisions([bag_row()], contributions, 90) == []


def test_unknown_shipping_means_no_decision():
    # No delivery cost entered by the owner: shipping not known.
    contributions = product_contributions(bag_orders(delivery=None))
    assert contributions[product_key(BAG)].missing == ("shipping_cost",)
    assert stop_selling_decisions([bag_row()], contributions, 90) == []


def test_no_purchase_cost_means_no_decision():
    contributions = product_contributions(bag_orders(unit_cost=None))
    assert contributions[product_key(BAG)].amount is None
    assert stop_selling_decisions([bag_row(cost=None)], contributions, 90) == []


def test_a_positive_or_zero_contribution_is_no_decision():
    # Cost 10 instead of 40: 50.00 − 10.00 − 20.00 − 1.50 = +18.50 per order.
    positive = product_contributions(bag_orders(unit_cost="10"))
    assert positive[product_key(BAG)].amount == D("92.50")  # 5 × 18.50
    assert stop_selling_decisions([bag_row(cost="50")], positive, 90) == []
    # Cost 28.50: 50.00 − 28.50 − 20.00 − 1.50 = 0.00 exactly: not negative.
    zero = product_contributions(bag_orders(unit_cost="28.50"))
    assert zero[product_key(BAG)].amount == D("0.00")
    assert stop_selling_decisions([bag_row(cost="142.50")], zero, 90) == []


def test_deleted_products_and_lines_without_a_product_get_no_decision():
    contributions = product_contributions(bag_orders())
    deleted = bag_row(deleted=True)
    no_product = replace(bag_row(), product_id=None)
    assert stop_selling_decisions([deleted, no_product], contributions, 90) == []


def test_a_product_with_no_contribution_row_gets_no_decision():
    assert stop_selling_decisions([bag_row()], {}, 90) == []


# ---- one card per product: stop_selling is stronger than loss / thin_margin ---------


def test_stop_selling_replaces_the_loss_and_thin_margin_cards_of_the_same_product():
    bag, other = uuid4(), uuid4()

    def decision(product, reason):
        return ProfitDecision(product, reason, (), "high")

    found = strongest_only(
        [decision(bag, "loss"), decision(other, "thin_margin"), decision(bag, "thin_margin")],
        [decision(bag, "stop_selling")],
    )
    assert [(d.product_id, d.reason) for d in found] == [
        (other, "thin_margin"),
        (bag, "stop_selling"),
    ]


# ---- the explanation: values copied only ------------------------------------------


@pytest.mark.anyio
async def test_the_draft_llm_writes_the_stop_selling_sentence_with_the_values_only():
    contributions = product_contributions(bag_orders())
    (decision,) = stop_selling_decisions([bag_row()], contributions, 90)
    assert '"reason": "stop_selling"' in explanation_prompt(decision)

    text = await explain(DraftLLM(), explanation_prompt(decision), allowed_numbers(decision))

    assert text == (
        "בתקופה של 90 ימים נמכרו 5 יחידות של המוצר, ואחרי העלות, ההחזרות, המשלוח"
        " והעמלות המכירות שלו הפסידו 57.50 ₪. אולי כדאי להפסיק למכור אותו, או לשנות"
        " את המחיר או את העלות. ההחלטה שלך."
    )


# ---- the profit job (real database, Row-Level Security on) --------------------------


@pytest.fixture
async def stop_shop(test_db, two_stores):
    """Store A (Asia/Jerusalem, ILS). NOW = 2026-12-16 10:00 UTC, so the 90-day period is
    2026-09-17 .. 2026-12-15 and the 30-day one 2026-11-16 .. 2026-12-15. One delivery
    costs the owner 20.00; no order charges shipping; every price has VAT 18% inside.

      Bag   cost 40, 5 orders in October (only in the 90 days), fees 1.50 each:
            5 × (50.00 − 40.00 − 20.00 − 1.50) = 5 × −11.50 = −57.50 -> stop_selling.
      Lamp  cost 60, 5 orders in December (in both periods), fees 1.50 each:
            5 × (50.00 − 60.00 − 20.00 − 1.50) = 5 × −31.50 = −157.50 -> stop_selling;
            its simple profit 250.00 − 300.00 = −50.00 is a loss too, but only the
            stronger card is kept, and its old pending loss card goes.
      Mug   cost 40, 5 orders in October paid by bank transfer: fees not known ->
            no decision (the contribution would be a guess).
    """
    with psycopg.connect(test_db.admin) as conn:
        a = ContributionRows(conn, two_stores.store_a)
        a.delivery_cost("20")
        bag_v = a.variant(bag := a.product("Bag"))
        a.cost(bag_v, "40", "manual")
        lamp_v = a.variant(lamp := a.product("Lamp"))
        a.cost(lamp_v, "60", "manual")
        mug_v = a.variant(mug := a.product("Mug"))
        a.cost(mug_v, "40", "manual")
        for day in range(1, 6):
            bag_order = a.sale(f"2026-10-0{day} 10:00", "0", "0", 1, "1.50")
            a.line(bag_order, bag_v, 1, "59.00", "0", "9.00")
            lamp_order = a.sale(f"2026-12-0{day} 10:00", "0", "0", 1, "1.50")
            a.line(lamp_order, lamp_v, 1, "59.00", "0", "9.00")
            mug_order = a.sale(f"2026-10-0{day} 11:00", "0", "0", 1, None)
            a.line(mug_order, mug_v, 1, "59.00", "0", "9.00")
    two_stores.bag, two_stores.lamp, two_stores.mug = bag, lamp, mug
    two_stores.old_loss = add_decision(test_db, two_stores.store_a, lamp, "loss")
    two_stores.engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield two_stores
    await two_stores.engine.dispose()


@pytest.mark.anyio
async def test_the_job_saves_stop_selling_and_keeps_one_card_per_product(stop_shop, test_db):
    counts = await refresh_profit_decisions(stop_shop.store_a, stop_shop.engine, DraftLLM(), NOW)

    assert counts == {
        "created": 2,
        "updated": 0,
        "removed": 1,  # the lamp's pending loss card
        "skipped_recent": 0,
        "no_explanation": 0,
    }
    saved = decisions(test_db, stop_shop.store_a)
    assert set(saved) == {
        (stop_shop.bag, "stop_selling", "pending"),
        (stop_shop.lamp, "stop_selling", "pending"),
    }
    bag = saved[(stop_shop.bag, "stop_selling", "pending")]
    assert bag[4] == [
        {"name": "units_sold", "value": "5", "unit": "units"},
        {"name": "revenue", "value": "250.00", "unit": "ILS"},
        {"name": "contribution", "value": "-57.50", "unit": "ILS"},
        {"name": "period_days", "value": "90", "unit": "days"},
    ]
    assert bag[5] == "high"
    lamp = saved[(stop_shop.lamp, "stop_selling", "pending")]
    assert {"name": "contribution", "value": "-157.50", "unit": "ILS"} in lamp[4]
    assert "הפסידו 157.50 ₪" in lamp[6]


@pytest.mark.anyio
async def test_store_b_never_gets_store_a_stop_selling(stop_shop, test_db):
    await refresh_profit_decisions(stop_shop.store_b, stop_shop.engine, DraftLLM(), NOW)
    assert decisions(test_db, stop_shop.store_b) == {}
