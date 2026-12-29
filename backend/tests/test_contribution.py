"""Full contribution margin (M-2.4), the pure part: every number calculated by hand.

  contribution = revenue − cost − returns + restocked cost + shipping share − fees share

Revenue and cost come from the M-2.1 engine (LineProfit), so here the lines are
written directly as engine results.
"""

from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest

from app.profit.contribution import (
    ContributionLine,
    ContributionOrder,
    ReturnedItem,
    contribution_totals,
    line_contributions,
    product_contributions,
    shipping_net,
    split_by_share,
)
from app.profit.profit import LineProfit
from app.stats.summary import ProductRef, product_key

D = Decimal
SHIRT = ProductRef(uuid4(), "gid://shopify/Product/1", "Shirt", False)
MUG = ProductRef(uuid4(), "gid://shopify/Product/2", "Mug", False)


def sold(quantity, revenue, unit_cost):
    """An engine line: `quantity` units for `revenue` without VAT, at `unit_cost` each."""
    cost = None if unit_cost is None else D(unit_cost) * quantity
    profit = None if cost is None else D(revenue) - cost
    unit = None if unit_cost is None else D(unit_cost)
    return LineProfit(uuid4(), quantity, D(revenue), unit, cost, profit)


def returned(quantity, subtotal, tax, restocked):
    return ReturnedItem(quantity, D(subtotal), D(tax), restocked)


def order(lines, shipping="0", shipping_tax="0", shipping_lines=0, fees=None, delivery=None):
    return ContributionOrder(
        taxes_included=True,
        shipping=D(shipping),
        shipping_tax=D(shipping_tax),
        shipping_lines=shipping_lines,
        payment_fees=None if fees is None else D(fees),
        delivery_cost=None if delivery is None else D(delivery),
        lines=tuple(lines),
        cancelled=False,
        shipping_refunded=D("0"),  # nothing refunded for shipping
        total_refunded=D("0"),  # only used to find refunds we cannot place
    )


def line(product, profit_line, returns=()):
    return ContributionLine(product, profit_line, tuple(returns))


# ---- split_by_share ---------------------------------------------------------------


def test_split_by_revenue_share_with_largest_remainder():
    # 5.42 = 542 agorot over 100 : 50 -> 361.33 and 180.67 agorot. Floors 361 + 180 = 541;
    # the 1 agora left goes to the largest remainder (0.67, the second line).
    assert split_by_share(D("5.42"), [D("100.00"), D("50.00")]) == [D("3.61"), D("1.81")]


def test_split_ties_go_to_the_first_line():
    # 10.00 in three: 333.33 agorot each, 1 agora left; all remainders equal -> the first.
    assert split_by_share(D("10.00"), [D(1), D(1), D(1)]) == [D("3.34"), D("3.33"), D("3.33")]


def test_split_a_negative_amount():
    # Shipping can cost more than the customer paid: −5.42 splits like 5.42, signs kept.
    assert split_by_share(D("-5.42"), [D("100"), D("50")]) == [D("-3.61"), D("-1.81")]


def test_split_with_zero_weights_is_equal():
    assert split_by_share(D("1.00"), [D(0), D(0)]) == [D("0.50"), D("0.50")]


def test_split_parts_always_add_up_to_the_amount():
    weights = [D("33.33"), D("12.5"), D("0.01"), D("70")]
    for amount in ("0.00", "0.01", "0.03", "7.77", "100.00", "-12.34", "999.99"):
        parts = split_by_share(D(amount), weights)
        assert sum(parts, D(0)) == D(amount)
        assert all(part == part.quantize(D("0.01")) for part in parts)


def test_split_refuses_negative_weights():
    with pytest.raises(ValueError):
        split_by_share(D("1.00"), [D("2"), D("-1")])


def test_split_over_nothing_is_nothing():
    assert split_by_share(D("5.00"), []) == []


# ---- shipping of one order --------------------------------------------------------


def test_shipping_net_without_vat_minus_one_delivery():
    # Charged 30.00 incl. VAT, VAT 4.58 -> 25.42; one delivery costs 20 -> 5.42.
    assert shipping_net(order([], "30.00", "4.58", 1, delivery="20")) == D("5.42")


def test_shipping_on_top_of_prices_keeps_the_whole_charge():
    o = replace(order([], "30.00", "5.40", 1, delivery="20"), taxes_included=False)
    assert shipping_net(o) == D("10.00")  # VAT on top: 30.00 is already without VAT


def test_an_order_without_shipping_lines_costs_no_delivery():
    # Picked up in the shop: nothing charged, nothing paid to the courier.
    assert shipping_net(order([], "0", "0", 0, delivery="20")) == D("0")


def test_shipping_not_known_without_the_setting_or_the_shipping_lines():
    assert shipping_net(order([], "30.00", "4.58", 1, delivery=None)) is None
    assert shipping_net(order([], "30.00", "4.58", None, delivery="20")) is None


def test_a_cancelled_order_pays_no_courier():
    # Cancelled before it was sent: 25.42 charged without VAT, no delivery paid.
    o = replace(order([], "30.00", "4.58", 1, delivery="20"), cancelled=True)
    assert shipping_net(o) == D("25.42")


def test_refunded_shipping_leaves_the_orders_shipping_out():
    # A refunded shipping: cancelled (no courier) or returned (who paid the way back?).
    # Not known which, so the order's shipping is left out, charged and paid alike.
    o = replace(order([], "30.00", "4.58", 1, delivery="20"), shipping_refunded=D("30.00"))
    assert shipping_net(o) is None
    o = replace(o, shipping_refunded=None)  # synced before M-2.4: not known
    assert shipping_net(o) is None


# ---- one order's lines ------------------------------------------------------------


def two_line_order(returns_a=(), returns_b=(), fees="4.50", delivery="20", shipping_lines=1):
    """Shirt: 2 units, revenue 100.00, cost 30 each. Mug: 1 unit, 50.00, cost 20.
    Shipping 30.00 incl. VAT (4.58) -> net 5.42 -> 3.61 / 1.81. Fees 4.50 -> 3.00 / 1.50."""
    return order(
        [
            line(SHIRT, sold(2, "100.00", "30"), returns_a),
            line(MUG, sold(1, "50.00", "20"), returns_b),
        ],
        "30.00",
        "4.58",
        shipping_lines,
        fees,
        delivery,
    )


def test_contribution_of_each_line():
    a, b = line_contributions(two_line_order())
    assert (a.shipping, a.payment_fees) == (D("3.61"), D("3.00"))
    assert (b.shipping, b.payment_fees) == (D("1.81"), D("1.50"))
    assert a.amount == D("40.61")  # 100 − 60 + 3.61 − 3.00
    assert b.amount == D("30.31")  # 50 − 20 + 1.81 − 1.50
    assert a.missing == b.missing == ()


def test_a_restocked_return_gives_its_cost_back():
    # 1 shirt back in stock: 59.00 incl. VAT returned (VAT 9.00) -> 50.00; its cost 30 back.
    a, _ = line_contributions(two_line_order(returns_a=[returned(1, "59.00", "9.00", True)]))
    assert (a.returns, a.returned_units, a.restocked_cost) == (D("50.00"), 1, D("30"))
    assert a.amount == D("20.61")  # 100 − 60 − 50 + 30 + 3.61 − 3.00


def test_a_return_not_restocked_loses_the_item():
    # The mug did not come back to stock: 50.00 returned, no cost back.
    _, b = line_contributions(two_line_order(returns_b=[returned(1, "59.00", "9.00", False)]))
    assert (b.returns, b.restocked_cost) == (D("50.00"), D("0"))
    assert b.amount == D("-19.69")  # 50 − 20 − 50 + 0 + 1.81 − 1.50


def test_unknown_restock_means_no_contribution():
    a, _ = line_contributions(two_line_order(returns_a=[returned(1, "59.00", "9.00", None)]))
    assert a.amount is None and a.restocked_cost is None
    assert a.missing == ("restock",)


def test_unknown_fees_are_left_out_and_listed():
    a, b = line_contributions(two_line_order(fees=None))
    assert a.payment_fees is None and "payment_fees" in a.missing
    assert a.amount == D("43.61")  # 100 − 60 + 3.61, the fees not included (not guessed)
    assert b.amount == D("31.81")  # 50 − 20 + 1.81


def test_no_shipping_setting_leaves_shipping_out():
    a, _ = line_contributions(two_line_order(delivery=None))
    assert a.shipping is None and a.missing == ("shipping_cost",)
    assert a.amount == D("37.00")  # 100 − 60 − 3.00: neither charged nor paid shipping counted


def test_old_order_without_shipping_lines_leaves_shipping_out():
    a, _ = line_contributions(two_line_order(shipping_lines=None))
    assert a.shipping is None and a.missing == ("shipping_cost",)


def test_missing_cost_means_no_contribution():
    o = order([line(SHIRT, sold(1, "50.00", None), [returned(1, "59.00", "9.00", True)])])
    (a,) = line_contributions(o)
    assert a.amount is None and a.restocked_cost is None
    assert a.missing == ("cost", "payment_fees", "shipping_cost")


def test_free_order_splits_by_units():
    # Two free lines (revenue 0): 1 and 3 units. Shipping 4.72 incl. VAT 0.72 -> 4.00,
    # no delivery cost (pickup point paid by the customer) -> 1.00 / 3.00.
    o = order(
        [line(SHIRT, sold(1, "0", "5")), line(MUG, sold(3, "0", "5"))],
        "4.72",
        "0.72",
        1,
        "0",
        "0",
    )
    a, b = line_contributions(o)
    assert (a.shipping, b.shipping) == (D("1.00"), D("3.00"))


def test_returns_without_vat_when_vat_is_on_top():
    o = order([line(SHIRT, sold(1, "50.00", "30"), [returned(1, "50.00", "9.00", False)])])
    o = replace(o, taxes_included=False)
    (a,) = line_contributions(o)
    assert a.returns == D("50.00")  # the subtotal has no VAT inside


# ---- per product and totals -------------------------------------------------------


def test_one_product_over_two_orders():
    first = two_line_order(returns_a=[returned(1, "59.00", "9.00", True)])
    second = order([line(SHIRT, sold(1, "50.00", "30"))], "0", "0", 0, "1.20", "20")
    rows = product_contributions([first, second])
    shirt = rows[product_key(SHIRT)]
    assert shirt.revenue == D("150.00")
    assert shirt.cost == D("90")
    assert (shirt.returns, shirt.returned_units, shirt.restocked_cost) == (D("50.00"), 1, D("30"))
    assert (shirt.shipping, shirt.payment_fees) == (D("3.61"), D("4.20"))
    assert shirt.amount == D("39.41")  # 150 − 90 − 50 + 30 + 3.61 − 4.20
    assert shirt.margin == D("39.41") / D("150.00")
    assert shirt.missing == ()


def test_one_order_without_shipping_leaves_the_products_whole_shipping_out():
    first = two_line_order()  # shirt: shipping 3.61 known
    second = order([line(SHIRT, sold(1, "50.00", "30"))], "0", "0", None, "1.20", "20")
    shirt = product_contributions([first, second])[product_key(SHIRT)]
    assert shirt.shipping is None and shirt.missing == ("shipping_cost",)
    assert shirt.amount == D("55.80")  # 150 − 90 − 4.20: the known 3.61 is not counted either


def test_totals():
    first = two_line_order(returns_b=[returned(1, "59.00", "9.00", False)])
    second = order([line(SHIRT, sold(1, "50.00", "30"))], "0", "0", 0, None, "20")
    orders = [first, second]
    totals = contribution_totals(product_contributions(orders).values(), orders)
    sums = totals.sums
    assert sums.revenue == D("200.00")
    assert sums.returns == D("50.00") and sums.returned_units == 1
    assert sums.shipping == D("5.42")
    assert sums.payment_fees is None  # the second order's fees are unknown
    # 200 − 110 − 50 + 0 + 5.42, fees not included
    assert sums.amount == D("45.42")
    assert sums.missing == ("payment_fees",)
    assert (totals.orders, totals.orders_without_fees, totals.orders_without_shipping) == (2, 1, 0)


def test_totals_are_none_when_one_product_has_no_contribution():
    first = two_line_order()
    second = order([line(MUG, sold(1, "50.00", None))], fees="0", delivery="20")
    orders = [first, second]
    totals = contribution_totals(product_contributions(orders).values(), orders)
    assert totals.sums.amount is None and totals.sums.margin is None
    assert totals.sums.missing == ("cost",)


def test_empty_totals():
    totals = contribution_totals([], [])
    assert totals.sums.amount == D(0) and totals.sums.margin is None
    assert totals.sums.missing == ()
    assert (totals.orders, totals.orders_without_fees, totals.orders_without_shipping) == (0, 0, 0)


@pytest.mark.parametrize("revenue", ["0", "-1"])
def test_no_margin_without_revenue(revenue):
    o = order([line(SHIRT, sold(1, revenue, "0"))], fees="0", delivery="0")
    assert product_contributions([o])[product_key(SHIRT)].margin is None


# ---- refunds the order lines do not explain -----------------------------------------


def cancelled_order(shipping_refunded, total_refunded="147.00"):
    """117.00 incl. VAT (17.85) -> 99.15, cost 85; shipping 30.00 incl. VAT 4.58;
    delivery 20; Shopify Payments fee 3.70. Cancelled and refunded in full:
    the unit back in stock (99.15 returned, cost 85 back), 117 + 30 = 147.00 refunded."""
    o = order(
        [line(SHIRT, sold(1, "99.15", "85"), [returned(1, "117.00", "17.85", True)])],
        "30.00",
        "4.58",
        1,
        "3.70",
        "20",
    )
    return replace(
        o,
        cancelled=True,
        shipping_refunded=None if shipping_refunded is None else D(shipping_refunded),
        total_refunded=D(total_refunded),
    )


def test_a_cancelled_refunded_order_loses_only_the_fee():
    # 99.15 − 85 − 99.15 + 85 − 3.70 = −3.70; shipping refunded -> left out.
    # (Before the fix the shipping counted: +25.42 − 20 = +5.42 -> +1.72, a wrong "profit".)
    (a,) = line_contributions(cancelled_order("30.00"))
    assert a.amount == D("-3.70")
    assert a.shipping is None and a.missing == ("shipping_cost",)


def test_refunded_money_we_cannot_place_means_no_contribution():
    # 147.00 refunded, but the lines explain 117.00 and the shipping 0: 30.00 went back
    # some other way (e.g. an order adjustment). Never shown as a known contribution.
    (a,) = line_contributions(cancelled_order("0"))
    assert a.amount is None and "refunds" in a.missing


def test_old_order_with_unknown_shipping_refund_and_money_unplaced():
    # Shipping refund not known (old row): only the lines explain -> 30.00 unplaced.
    (a,) = line_contributions(cancelled_order(None))
    assert a.amount is None and a.missing == ("refunds", "shipping_cost")


def test_one_agora_of_rounding_is_not_a_missing_refund():
    (a,) = line_contributions(cancelled_order("30.00", total_refunded="147.01"))
    assert a.amount == D("-3.70")


def test_refunds_when_vat_is_on_top_count_with_their_tax():
    # VAT on top: the customer got 100.00 + 18.00 tax = 118.00 back for the line.
    o = order([line(SHIRT, sold(1, "100.00", "50"), [returned(1, "100.00", "18.00", True)])])
    o = replace(o, taxes_included=False, total_refunded=D("118.00"))
    (a,) = line_contributions(o)
    assert "refunds" not in a.missing and a.returns == D("100.00")
