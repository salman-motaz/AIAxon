"""Profit per product on screen (M-2.2): margin, flags, cost sources, totals.

Pure code, no database. Every expected number was calculated by hand (in the
comments). The rules:
  margin = profit / revenue                 (None if no profit or no revenue)
  flag   = no_cost  if any unit sold has no cost (no profit, ask for it)
           loss     if profit < 0
           thin     if margin < 10% (THIN_MARGIN), or no revenue at all
           ok       otherwise
Returns, shipping and fees are not part of this profit (M-2.4).
"""

from datetime import UTC, date, datetime
from decimal import Decimal as D
from uuid import uuid4

from app.costs.costs import CostPeriod
from app.money.vat import VatRate
from app.profit.profit import LineProfit, ProfitLine, ProfitOrder, order_profit
from app.profit.summary import (
    THIN_MARGIN,
    SoldProfitLine,
    SourcedCost,
    flag_of,
    margin_of,
    product_profits,
    profit_totals,
    rates_in_period,
    source_on,
)
from app.stats.summary import ProductRef

MAY_15 = datetime(2026, 5, 15, 12, 0, tzinfo=UTC)
JUNE_1 = datetime(2026, 6, 1, tzinfo=UTC)
JUNE_10 = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def product(title, deleted=False):
    return ProductRef(uuid4(), f"gid://shopify/Product/{title}", title, deleted)


def line(variant_id, quantity, revenue, cost):
    """A line as the M-2.1 engine returns it. cost None = no cost known."""
    revenue = D(revenue)
    if cost is None:
        return LineProfit(variant_id, quantity, revenue, None, None, None)
    cost = D(cost)
    return LineProfit(variant_id, quantity, revenue, cost / quantity, cost, revenue - cost)


def sold(product_ref, variant_id, quantity, revenue, cost, when=MAY_15):
    return SoldProfitLine(product_ref, when, line(variant_id, quantity, revenue, cost))


def manual(cost, valid_from=None, valid_to=None, source="manual"):
    return SourcedCost(CostPeriod(D(cost), valid_from, valid_to), source)


# ---- margin_of and flag_of -----------------------------------------------------


def test_thin_margin_is_10_percent():
    assert THIN_MARGIN == D("0.10")


def test_margin_is_profit_over_revenue():
    assert margin_of(D("100.00"), D("25.00")) == D("0.25")
    assert margin_of(D("100.00"), D("-5.00")) == D("-0.05")


def test_no_margin_without_profit_or_revenue():
    assert margin_of(D("100.00"), None) is None  # no cost -> no profit -> no margin
    assert margin_of(D("0"), D("-5")) is None  # a free line: no revenue to divide by


def test_exactly_10_percent_is_not_thin():
    # 10.00 / 100.00 = 0.10 exactly: on the line, not under it.
    assert flag_of(D("100.00"), D("10.00")) == "ok"


def test_just_under_10_percent_is_thin():
    # 9.99 / 100.00 = 0.0999 < 0.10.
    assert flag_of(D("100.00"), D("9.99")) == "thin"


def test_zero_profit_is_thin():
    assert flag_of(D("100.00"), D("0.00")) == "thin"


def test_one_agora_below_zero_is_a_loss():
    assert flag_of(D("100.00"), D("-0.01")) == "loss"


def test_no_cost_is_no_cost():
    assert flag_of(D("100.00"), None) == "no_cost"


def test_free_line_with_a_cost_is_a_loss():
    # Revenue 0, cost 5 -> profit −5.
    assert flag_of(D("0"), D("-5")) == "loss"


def test_free_line_with_free_cost_is_thin():
    # Revenue 0, cost 0 -> profit 0: nothing earned at all.
    assert flag_of(D("0"), D("0")) == "thin"


def test_the_thin_test_is_exact_not_rounded():
    # 0.09995 would show as "10.0%", but it is under 10%: still thin.
    assert flag_of(D("100.00"), D("9.995")) == "thin"


# ---- source_on: which cost period was used ---------------------------------------


def test_source_of_the_cost_in_force_at_the_sale():
    # The store's cost until June 1st, then a cost the owner typed.
    history = [manual("80", None, JUNE_1, source="store"), manual("85", JUNE_1, None)]
    assert source_on(MAY_15, history) == "store"
    assert source_on(JUNE_1, history) == "manual"  # valid_from is included
    assert source_on(JUNE_10, history) == "manual"


def test_no_source_when_no_cost_covers_the_moment():
    assert source_on(MAY_15, [manual("85", JUNE_1, None)]) is None
    assert source_on(MAY_15, []) is None


# ---- product_profits -------------------------------------------------------------


def test_the_intent_example_through_the_engine():
    # 117.00 incl. VAT, tax 17.85 -> 99.15 without VAT; cost 85 -> profit 14.15.
    # Margin 14.15 / 99.15 = 0.14271... = 14.3%: above 10% -> ok.
    shirt = product("Shirt")
    variant = uuid4()
    order = ProfitOrder(
        processed_at=MAY_15,
        taxes_included=True,
        vat_rate=D("0.18"),
        lines=(ProfitLine(variant, 1, D("117.00"), D("0"), D("17.85")),),
    )
    costs = {variant: [manual("85")]}
    periods = {variant: [c.period for c in costs[variant]]}
    (engine_line,) = order_profit(order, periods).lines

    (row,) = product_profits([SoldProfitLine(shirt, MAY_15, engine_line)], costs)
    assert (row.product_id, row.title, row.deleted) == (shirt.product_id, "Shirt", False)
    assert (row.units, row.revenue, row.cost, row.profit) == (1, D("99.15"), D("85"), D("14.15"))
    assert row.margin == D("14.15") / D("99.15")
    assert D("0.1427") < row.margin < D("0.1428")
    assert row.flag == "ok"
    assert (row.units_without_cost, row.cost_sources, row.missing_variants) == (0, ("manual",), ())


def test_lines_of_one_product_are_added_up():
    # Two variants of one product, in two sales:
    # revenue 99.15 + 2 × 50.00 = 199.15; cost 85 + 2 × 40 = 165; profit 34.15.
    # Margin 34.15 / 199.15 = 0.1714... -> ok.
    shirt = product("Shirt")
    red, blue = uuid4(), uuid4()
    costs = {red: [manual("85")], blue: [manual("40", source="csv")]}
    (row,) = product_profits(
        [sold(shirt, red, 1, "99.15", "85"), sold(shirt, blue, 2, "100.00", "80")], costs
    )
    assert (row.units, row.revenue, row.cost, row.profit) == (3, D("199.15"), D("165"), D("34.15"))
    assert row.flag == "ok"
    assert row.cost_sources == ("csv", "manual")  # sorted, each once


def test_one_variant_without_cost_makes_the_whole_product_no_cost():
    # Red has a cost, blue has none: a profit from red alone would look like the
    # product's profit, so there is none. Blue is the variant to ask about.
    shirt = product("Shirt")
    red, blue = uuid4(), uuid4()
    costs = {red: [manual("85")]}
    (row,) = product_profits(
        [
            sold(shirt, red, 1, "99.15", "85"),
            sold(shirt, blue, 2, "100.00", None),
            sold(shirt, blue, 1, "50.00", None),
        ],
        costs,
    )
    assert (row.units, row.revenue) == (4, D("249.15"))  # revenue is still known
    assert (row.cost, row.profit, row.margin) == (None, None, None)
    assert row.flag == "no_cost"
    assert row.units_without_cost == 3
    assert row.missing_variants == (blue,)  # each once
    assert row.cost_sources == ("manual",)  # red's cost was still used


def test_line_without_variant_has_no_cost_and_nothing_to_ask_for():
    # A deleted or custom item: no variant, so a cost can never be entered for it.
    old_hat = ProductRef(None, "gid://shopify/Product/9", "Old hat", True)
    (row,) = product_profits([sold(old_hat, None, 1, "20.00", None)], {})
    assert (row.product_id, row.deleted, row.flag) == (None, True, "no_cost")
    assert row.missing_variants == ()  # None is not a variant to send the owner to
    assert row.units_without_cost == 1


def test_a_deleted_product_has_nothing_to_ask_for_even_if_its_variant_is_known():
    # The Costs screen lists only products still in the store, so sending the owner
    # there for this variant would be a dead end.
    variant = uuid4()
    (row,) = product_profits([sold(product("Gone", deleted=True), variant, 1, "20.00", None)], {})
    assert row.flag == "no_cost"
    assert row.missing_variants == ()
    assert profit_totals([row]).products_needing_cost == 0


def test_cost_change_in_the_period_lists_both_sources():
    # Sold on May 15 with the store's cost 80, on June 10 with the typed cost 85.
    # Revenue 2 × 99.15 = 198.30; cost 80 + 85 = 165; profit 33.30.
    shirt = product("Shirt")
    variant = uuid4()
    costs = {variant: [manual("80", None, JUNE_1, source="store"), manual("85", JUNE_1, None)]}
    (row,) = product_profits(
        [
            sold(shirt, variant, 1, "99.15", "80", when=MAY_15),
            sold(shirt, variant, 1, "99.15", "85", when=JUNE_10),
        ],
        costs,
    )
    assert (row.cost, row.profit) == (D("165"), D("33.30"))
    assert row.cost_sources == ("manual", "store")


def test_a_period_not_used_is_not_a_source():
    # A CSV cost that ended before the sale was not used: only "manual" is listed.
    shirt = product("Shirt")
    variant = uuid4()
    costs = {variant: [manual("70", None, JUNE_1, source="csv"), manual("85", JUNE_1, None)]}
    (row,) = product_profits([sold(shirt, variant, 1, "99.15", "85", when=JUNE_10)], costs)
    assert row.cost_sources == ("manual",)


def test_flags_per_product():
    v = [uuid4() for _ in range(5)]
    costs = {v[0]: [manual("85")], v[1]: [manual("95")], v[2]: [manual("110")], v[4]: [manual("5")]}
    rows = product_profits(
        [
            sold(product("Ok"), v[0], 1, "99.15", "85"),  # 14.15 / 99.15 = 14.3% -> ok
            sold(product("Thin"), v[1], 1, "99.15", "95"),  # 4.15 / 99.15 = 4.2% -> thin
            sold(product("Loss"), v[2], 1, "99.15", "110"),  # −10.85 -> loss
            sold(product("Missing"), v[3], 1, "99.15", None),  # no cost -> no_cost
            sold(product("Free"), v[4], 1, "0", "5"),  # revenue 0, cost 5 -> −5 -> loss
        ],
        costs,
    )
    assert {row.title: row.flag for row in rows} == {
        "Ok": "ok",
        "Thin": "thin",
        "Loss": "loss",
        "Missing": "no_cost",
        "Free": "loss",
    }


def test_order_is_loss_thin_no_cost_ok_then_revenue_then_title():
    v = uuid4()
    costs = {v: [manual("0")]}  # cost 0: profit = revenue, so only the given cost counts

    def row(title, revenue, cost):
        return sold(product(title), v, 1, revenue, cost)

    rows = product_profits(
        [
            row("Ok small", "10.00", "0"),
            row("No cost", "500.00", None),
            row("Ok big", "300.00", "0"),
            row("Thin", "100.00", "95"),
            row("Loss b", "50.00", "60"),
            row("Loss a", "50.00", "70"),  # same revenue as "Loss b": by title
            row("Loss big", "80.00", "90"),
        ],
        costs,
    )
    assert [r.title for r in rows] == [
        "Loss big",  # loss, revenue 80
        "Loss a",  # loss, revenue 50, title a < b
        "Loss b",
        "Thin",
        "No cost",
        "Ok big",  # ok, revenue 300
        "Ok small",  # ok, revenue 10
    ]


# ---- profit_totals ---------------------------------------------------------------


def test_totals_when_every_product_has_a_cost():
    # Revenue 99.15 + 99.15 = 198.30; cost 85 + 95 = 180; profit 18.30.
    # Margin 18.30 / 198.30 = 0.0922... -> thin.
    a, b = uuid4(), uuid4()
    rows = product_profits(
        [sold(product("A"), a, 1, "99.15", "85"), sold(product("B"), b, 1, "99.15", "95")],
        {a: [manual("85")], b: [manual("95")]},
    )
    totals = profit_totals(rows)
    assert (totals.revenue, totals.cost, totals.profit) == (D("198.30"), D("180"), D("18.30"))
    assert totals.margin == D("18.30") / D("198.30")
    assert totals.flag == "thin"
    assert (totals.products, totals.products_without_cost) == (2, 0)


def test_no_total_profit_when_any_product_has_no_cost():
    # B has no cost: a total from A alone would look like the store's profit.
    a, b = uuid4(), uuid4()
    rows = product_profits(
        [sold(product("A"), a, 1, "99.15", "85"), sold(product("B"), b, 2, "100.00", None)],
        {a: [manual("85")]},
    )
    totals = profit_totals(rows)
    assert totals.revenue == D("199.15")  # revenue is still known: 99.15 + 100.00
    assert (totals.cost, totals.profit, totals.margin) == (None, None, None)
    assert totals.flag == "no_cost"
    assert (totals.products, totals.products_without_cost) == (2, 1)
    assert totals.products_needing_cost == 1  # B's variant can still get a cost


def test_totals_of_an_empty_period():
    totals = profit_totals([])
    assert (totals.revenue, totals.cost, totals.profit) == (D("0"), D("0"), D("0"))
    assert totals.margin is None
    assert totals.flag == "ok"  # nothing sold: nothing to warn about
    assert (totals.products, totals.products_without_cost) == (0, 0)


# ---- rates_in_period -------------------------------------------------------------

RATES = [VatRate(date(2015, 10, 1), D("0.17")), VatRate(date(2025, 1, 1), D("0.18"))]


def test_vat_rate_in_force_in_the_period():
    assert rates_in_period(date(2026, 12, 1), date(2026, 12, 15), RATES) == [RATES[1]]


def test_period_across_a_rate_change_has_both_rates():
    assert rates_in_period(date(2024, 12, 20), date(2025, 1, 10), RATES) == RATES


def test_a_rate_that_starts_after_the_period_is_not_listed():
    assert rates_in_period(date(2024, 6, 1), date(2024, 6, 30), RATES) == [RATES[0]]
