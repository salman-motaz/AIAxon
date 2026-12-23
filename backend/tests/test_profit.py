"""Profit per product (M-2.1, intent §6 type 2): selling price without VAT − purchase
cost. Every expected number here was calculated by hand (written in the comments),
and the 50 random orders are checked against a separate hand calculation done with
exact fractions, not with the engine's Decimal code.

Not here (later steps): margin % and loss flags (M-2.2); returns, shipping, fees and
ad spend (M-2.4, contribution margin).
"""

import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from fractions import Fraction
from uuid import uuid4

from app.costs.costs import CostPeriod
from app.profit.profit import (
    ProfitLine,
    ProfitOrder,
    order_profit,
    profit_per_variant,
    unit_profit,
)

VAT_18 = D("0.18")
MAY_15 = datetime(2026, 5, 15, 12, 0, tzinfo=UTC)
JUNE_1 = datetime(2026, 6, 1, tzinfo=UTC)
JUNE_10 = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def always(cost: str) -> list[CostPeriod]:
    """A cost history with one cost that applies at every moment."""
    return [CostPeriod(D(cost), None, None)]


def one_line_order(line: ProfitLine, taxes_included: bool = True, when=MAY_15) -> ProfitOrder:
    return ProfitOrder(
        processed_at=when, taxes_included=taxes_included, vat_rate=VAT_18, lines=(line,)
    )


# ---- unit_profit -----------------------------------------------------------------


def test_the_intent_example_117_incl_vat_bought_at_85():
    # VAT inside 117.00: 117 × 0.18 / 1.18 = 17.847... -> 17.85, so 99.15 without VAT.
    # 99.15 − 85 = 14.15 (the intent rounds it to "14₪"; not the 32₪ the owner may think).
    assert unit_profit(D("117.00"), D("85"), VAT_18) == D("14.15")


def test_a_loss_is_negative():
    # VAT inside 99.00: 99 × 0.18 / 1.18 = 15.1016... -> 15.10, so 83.90 without VAT.
    # 83.90 − 90 = −6.10: sold at a loss, even though 99 > 90.
    assert unit_profit(D("99.00"), D("90"), VAT_18) == D("-6.10")


def test_a_price_without_vat_is_used_as_it_is():
    # The store's prices do not include VAT: 100.00 − 70 = 30.00.
    assert unit_profit(D("100.00"), D("70"), VAT_18, taxes_included=False) == D("30.00")


# ---- order_profit: one line ------------------------------------------------------


def test_quantity_and_discount():
    # 3 × 59.00 = 177.00, discount 27.00 -> 150.00 paid, VAT inside.
    # Shopify's tax: 150 × 0.18 / 1.18 = 22.881... -> 22.88. Without VAT: 150.00 − 22.88 = 127.12.
    # Cost 3 × 40 = 120. Profit 127.12 − 120 = 7.12.
    variant = uuid4()
    line = ProfitLine(
        variant, quantity=3, unit_price=D("59.00"), discount=D("27.00"), tax=D("22.88")
    )
    result = order_profit(one_line_order(line), {variant: always("40")})
    (only,) = result.lines
    assert only.revenue == D("127.12")
    assert (only.unit_cost, only.cost) == (D("40"), D("120"))
    assert only.profit == D("7.12")
    assert (result.revenue, result.cost, result.profit) == (D("127.12"), D("120"), D("7.12"))
    assert result.missing_cost == ()


def test_the_tax_the_platform_charged_is_used_not_one_recomputed():
    # Shopify spreads VAT rounding over an order's lines, so a line can carry 17.84
    # where the rate alone gives 17.85. What the store really keeps: 117.00 − 17.84 =
    # 99.16. Cost 85 -> profit 14.16 (not the 14.15 of unit_profit).
    variant = uuid4()
    line = ProfitLine(variant, quantity=1, unit_price=D("117.00"), discount=D("0"), tax=D("17.84"))
    result = order_profit(one_line_order(line), {variant: always("85")})
    assert (result.revenue, result.profit) == (D("99.16"), D("14.16"))


def test_taxes_not_included_tax_is_on_top():
    # 2 × 50.00 = 100.00, discount 10.00 -> 90.00 without VAT (VAT 16.20 is added on top).
    # Cost 2 × 30 = 60. Profit 90.00 − 60 = 30.00.
    variant = uuid4()
    line = ProfitLine(
        variant, quantity=2, unit_price=D("50.00"), discount=D("10.00"), tax=D("16.20")
    )
    result = order_profit(one_line_order(line, taxes_included=False), {variant: always("30")})
    assert (result.revenue, result.profit) == (D("90.00"), D("30.00"))


def test_a_free_line_is_a_loss_of_its_cost():
    # 100% discount: the customer paid 0, tax 0 -> revenue 0. Cost 25 -> profit −25.
    variant = uuid4()
    line = ProfitLine(variant, quantity=1, unit_price=D("59.00"), discount=D("59.00"), tax=D("0"))
    result = order_profit(one_line_order(line), {variant: always("25")})
    assert result.revenue == D("0")
    assert result.profit == D("-25")


def test_a_cost_with_4_decimals_is_kept_exact():
    # 2 × 117.00 = 234.00 paid. Shopify's tax on the whole line: 234 × 0.18 / 1.18 =
    # 35.694... -> 35.69, so 198.31 without VAT. Cost 2 × 12.3456 = 24.6912.
    # Profit 198.31 − 24.6912 = 173.6188, not rounded to agorot.
    variant = uuid4()
    line = ProfitLine(variant, quantity=2, unit_price=D("117.00"), discount=D("0"), tax=D("35.69"))
    result = order_profit(one_line_order(line), {variant: always("12.3456")})
    assert result.cost == D("24.6912")
    assert result.profit == D("173.6188")


# ---- order_profit: missing costs -------------------------------------------------


def two_line_order():
    # Line 1: 1 × 117.00, tax 17.85 -> 99.15. Line 2: 2 × 59.00 = 118.00, tax 18.00 -> 100.00.
    shirt, cap = uuid4(), uuid4()
    order = ProfitOrder(
        processed_at=MAY_15,
        taxes_included=True,
        vat_rate=VAT_18,
        lines=(
            ProfitLine(shirt, quantity=1, unit_price=D("117.00"), discount=D("0"), tax=D("17.85")),
            ProfitLine(cap, quantity=2, unit_price=D("59.00"), discount=D("0"), tax=D("18.00")),
        ),
    )
    return order, shirt, cap


def test_an_order_with_every_cost_known():
    order, shirt, cap = two_line_order()
    result = order_profit(order, {shirt: always("85"), cap: always("20")})
    # Revenue 99.15 + 100.00 = 199.15. Cost 85 + 2 × 20 = 125. Profit 14.15 + 60.00 = 74.15.
    assert [line.profit for line in result.lines] == [D("14.15"), D("60.00")]
    assert (result.revenue, result.cost, result.profit) == (D("199.15"), D("125"), D("74.15"))


def test_one_missing_cost_means_no_order_profit_never_a_guess():
    order, shirt, cap = two_line_order()
    result = order_profit(order, {shirt: always("85")})  # no cost for the cap
    assert result.revenue == D("199.15")  # what was sold is still known
    # A partial profit (14.15) would look like the whole order's profit: give none.
    assert result.cost is None and result.profit is None
    assert result.missing_cost == (cap,)
    shirt_line, cap_line = result.lines
    assert shirt_line.profit == D("14.15")  # the costed line keeps its own profit
    assert (cap_line.unit_cost, cap_line.cost, cap_line.profit) == (None, None, None)
    assert cap_line.revenue == D("100.00")


def test_a_missing_cost_is_never_zero():
    variant = uuid4()
    line = ProfitLine(variant, quantity=1, unit_price=D("117.00"), discount=D("0"), tax=D("17.85"))
    result = order_profit(one_line_order(line), {})
    assert result.profit is None  # not 99.15, which a cost of 0 would give


def test_a_line_without_a_variant_has_no_cost():
    # The variant was deleted from the store, or it is a custom item: no cost can be known.
    line = ProfitLine(None, quantity=1, unit_price=D("117.00"), discount=D("0"), tax=D("17.85"))
    result = order_profit(one_line_order(line), {})
    assert result.lines[0].profit is None
    assert result.profit is None
    assert result.missing_cost == (None,)


def test_missing_cost_lists_each_variant_once_in_order():
    a, b = uuid4(), uuid4()
    order = ProfitOrder(
        processed_at=MAY_15,
        taxes_included=False,
        vat_rate=VAT_18,
        lines=(
            ProfitLine(b, quantity=1, unit_price=D("10"), discount=D("0"), tax=D("1.80")),
            ProfitLine(a, quantity=1, unit_price=D("10"), discount=D("0"), tax=D("1.80")),
            ProfitLine(b, quantity=1, unit_price=D("10"), discount=D("0"), tax=D("1.80")),
        ),
    )
    assert order_profit(order, {}).missing_cost == (b, a)


# ---- Cost history ----------------------------------------------------------------


def test_the_cost_in_force_on_the_sale_date_is_used():
    # Cost 80 until 2026-06-01, 85 from then on. 117.00 incl. VAT -> 99.15 without VAT.
    variant = uuid4()
    history = {
        variant: [
            CostPeriod(D("80"), None, JUNE_1),  # the first cost also covers earlier sales
            CostPeriod(D("85"), JUNE_1, None),
        ]
    }
    line = ProfitLine(variant, quantity=1, unit_price=D("117.00"), discount=D("0"), tax=D("17.85"))
    before = order_profit(one_line_order(line, when=MAY_15), history)
    after = order_profit(one_line_order(line, when=JUNE_10), history)
    long_ago = order_profit(one_line_order(line, when=datetime(2024, 1, 1, tzinfo=UTC)), history)
    assert before.profit == D("19.15")  # 99.15 − 80: the later change does not rewrite it
    assert after.profit == D("14.15")  # 99.15 − 85
    assert long_ago.profit == D("19.15")


# ---- profit_per_variant ----------------------------------------------------------


def test_profit_per_variant_over_many_orders():
    shirt, cap = uuid4(), uuid4()
    costs = {
        shirt: [CostPeriod(D("85"), None, None)],
        cap: [CostPeriod(D("20"), JUNE_1, None)],  # cap: cost known only from June 1
    }

    def order(when, variant, quantity, unit_price, tax):
        line = ProfitLine(variant, quantity, D(unit_price), D("0"), D(tax))
        return one_line_order(line, when=when)

    orders = [
        order(MAY_15, shirt, 1, "117.00", "17.85"),  # 99.15 − 85 = 14.15
        order(JUNE_10, shirt, 2, "117.00", "35.69"),  # 198.31 − 170 = 28.31
        order(MAY_15, cap, 1, "59.00", "9.00"),  # 50.00, no cost yet (before June 1)
        order(JUNE_10, cap, 3, "59.00", "27.00"),  # 150.00 − 60 = 90.00
    ]
    result = profit_per_variant(orders, costs)

    assert set(result) == {shirt, cap}
    s = result[shirt]
    assert (s.units, s.revenue, s.cost, s.profit, s.units_without_cost) == (
        3,
        D("297.46"),  # 99.15 + 198.31
        D("255"),  # 85 + 170
        D("42.46"),  # 14.15 + 28.31
        0,
    )
    c = result[cap]
    assert (c.units, c.revenue, c.units_without_cost) == (4, D("200.00"), 1)
    assert c.cost is None and c.profit is None  # 1 of 4 units has no cost: no guess


def test_profit_per_variant_loss_and_lines_without_a_variant():
    shirt = uuid4()
    orders = [
        # 99.00 incl. VAT, tax 15.10 -> 83.90; cost 90 -> −6.10 (a loss).
        one_line_order(ProfitLine(shirt, 1, D("99.00"), D("0"), D("15.10"))),
        # A deleted variant: 59.00, tax 9.00 -> 50.00, no cost possible.
        one_line_order(ProfitLine(None, 1, D("59.00"), D("0"), D("9.00"))),
    ]
    result = profit_per_variant(orders, {shirt: always("90")})
    assert result[shirt].profit == D("-6.10")
    gone = result[None]  # deleted / custom items, grouped under None
    assert (gone.units, gone.revenue, gone.profit, gone.units_without_cost) == (
        1,
        D("50.00"),
        None,
        1,
    )


def test_profit_per_variant_with_nothing_sold_is_empty():
    assert profit_per_variant([], {}) == {}


def test_money_stays_decimal():
    order, shirt, cap = two_line_order()
    result = order_profit(order, {shirt: always("85"), cap: always("20")})
    for value in (result.revenue, result.cost, result.profit, result.lines[0].profit):
        assert isinstance(value, D)


# ---- Done-when: 50 random orders match a hand calculation ------------------------
#
# The hand calculation below uses Fraction (exact fractions), a different code path
# from the engine's Decimal code, and follows the intent's recipe literally:
#   paid        = price × quantity − discount
#   without VAT = paid − tax  (prices include VAT)   or   paid  (VAT on top)
#   profit      = without VAT − cost × quantity
#   an order has no profit if any of its lines has no cost.

RATE = Fraction(18, 100)
COST_CHANGE = datetime(2026, 7, 1, tzinfo=UTC)


def round_to_agorot(value: Fraction) -> Fraction:
    """Half up, like a receipt (value is never negative here)."""
    return Fraction(math.floor(value * 100 + Fraction(1, 2)), 100)


def to_decimal(value: Fraction) -> D:
    """An amount in whole agorot -> Decimal, exactly."""
    return D(int(value * 100)) / 100


def hand_cost(variant, when, cost_table):
    """The cost by hand: (cost before COST_CHANGE, cost from it on), or None."""
    if variant not in cost_table:
        return None
    before, after = cost_table[variant]
    return before if when < COST_CHANGE else after


def hand_line(line, order, cost_table):
    """(revenue, profit) of one line by hand; profit None if there is no cost."""
    price, discount, tax = Fraction(line.unit_price), Fraction(line.discount), Fraction(line.tax)
    paid = price * line.quantity - discount
    revenue = paid - tax if order.taxes_included else paid
    cost = hand_cost(line.variant_id, order.processed_at, cost_table)
    if cost is None:
        return revenue, None
    return revenue, revenue - cost * line.quantity


def random_orders(rng, variants):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    orders = []
    for _ in range(50):
        taxes_included = rng.random() < 0.8  # mostly True, like Israeli stores
        lines = []
        for _ in range(rng.randint(1, 4)):
            price = Fraction(rng.randint(100, 99999), 100)  # 1.00 to 999.99
            quantity = rng.randint(1, 5)
            gross = price * quantity
            roll = rng.random()
            if roll < 0.6:
                discount = Fraction(0)
            elif roll < 0.95:
                discount = Fraction(rng.randint(1, int(gross * 100)), 100)  # up to all of it
            else:
                discount = gross  # a free line
            paid = gross - discount
            if taxes_included:
                tax = round_to_agorot(paid * RATE / (1 + RATE))  # VAT inside, as Shopify does
                if paid > 0 and rng.random() < 0.3:
                    # Shopify spreads rounding over the lines: a line's tax can be 0.01
                    # off the rate. The engine must use the tax it got, not recompute it.
                    tax += Fraction(rng.choice([-1, 1]), 100)
            else:
                tax = round_to_agorot(paid * RATE)  # VAT on top
            variant = rng.choice(variants + [None])  # None: deleted variant / custom item
            lines.append(
                ProfitLine(
                    variant_id=variant,
                    quantity=quantity,
                    unit_price=to_decimal(price),
                    discount=to_decimal(discount),
                    tax=to_decimal(tax),
                )
            )
        processed_at = start + timedelta(minutes=rng.randint(0, 365 * 24 * 60 - 1))
        orders.append(ProfitOrder(processed_at, taxes_included, VAT_18, tuple(lines)))
    return orders


def test_50_random_orders_match_a_hand_calculation():
    rng = random.Random(2121)  # fixed seed: the same 50 orders every run
    variants = [uuid4() for _ in range(10)]

    # Costs for 8 of the 10 variants, with 4 decimals; each changes on COST_CHANGE.
    cost_table = {}
    costs = {}
    for variant in variants[:8]:
        before = Fraction(rng.randint(1, 5000000), 10000)  # 0.0001 to 500.0000
        after = Fraction(rng.randint(1, 5000000), 10000)
        cost_table[variant] = (before, after)
        costs[variant] = [
            CostPeriod(D(int(before * 10000)) / 10000, None, COST_CHANGE),
            CostPeriod(D(int(after * 10000)) / 10000, COST_CHANGE, None),
        ]

    orders = random_orders(rng, variants)
    assert len(orders) == 50

    checked = 0
    any_without_cost = any_vat_on_top = any_discount = False
    any_tax_off_rate = any_free = any_no_variant = any_before = any_after = False
    for order in orders:
        result = order_profit(order, costs)
        hand_revenue = Fraction(0)
        hand_profit = Fraction(0)
        for line, got in zip(order.lines, result.lines, strict=True):
            revenue, profit = hand_line(line, order, cost_table)
            assert Fraction(got.revenue) == revenue
            if profit is None:
                assert got.profit is None
                hand_profit = None
            else:
                assert Fraction(got.profit) == profit
                if hand_profit is not None:
                    hand_profit += profit
            hand_revenue += revenue
            any_discount = any_discount or line.discount > 0
            any_free = any_free or line.discount == line.unit_price * line.quantity
            any_no_variant = any_no_variant or line.variant_id is None
            if order.taxes_included:
                paid = line.unit_price * line.quantity - line.discount
                rate_tax = round_to_agorot(Fraction(paid) * RATE / (1 + RATE))
                any_tax_off_rate = any_tax_off_rate or Fraction(line.tax) != rate_tax
        assert Fraction(result.revenue) == hand_revenue
        if hand_profit is None:
            assert result.profit is None and result.missing_cost
            any_without_cost = True
        else:
            assert Fraction(result.profit) == hand_profit
        any_vat_on_top = any_vat_on_top or not order.taxes_included
        any_before = any_before or order.processed_at < COST_CHANGE
        any_after = any_after or order.processed_at >= COST_CHANGE
        checked += 1

    assert checked == 50
    # The random data really covers the hard cases.
    assert any_without_cost and any_vat_on_top and any_discount
    assert any_tax_off_rate and any_free and any_no_variant and any_before and any_after
