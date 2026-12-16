"""Sales totals with Shopify's own definitions, so they can be checked against
Shopify's reports (S-1.3 Done-when). Every number here was calculated by hand.

Shopify's report lines:
  gross sales = price × quantity, before discounts   (without VAT)
  discounts                                          (without VAT)
  returns     = money given back for returned units  (without VAT)
  net sales   = gross sales − discounts − returns
  total sales = net sales + shipping (without VAT) + taxes
"""

from decimal import Decimal as D

from app.sales.totals import LineAmounts, OrderAmounts, ReturnAmounts, sales_totals

VAT_18 = D("0.18")


def test_order_from_the_dev_store_prices_include_vat():
    # Order #1002 on aiaxon-dev: 149.00 + 39.90 + 79.90 = 268.80, VAT inside = 41.01.
    order = OrderAmounts(
        taxes_included=True,
        vat_rate=VAT_18,
        lines=(
            LineAmounts(quantity=1, unit_price=D("149.00"), discount=D("0"), tax=D("22.73")),
            LineAmounts(quantity=1, unit_price=D("39.90"), discount=D("0"), tax=D("6.09")),
            LineAmounts(quantity=1, unit_price=D("79.90"), discount=D("0"), tax=D("12.19")),
        ),
        shipping=D("0"),
        shipping_tax=D("0"),
    )
    totals = sales_totals([order], [])
    assert totals.orders == 1 and totals.units_sold == 3
    assert totals.gross_sales == D("227.79")  # 268.80 − 41.01
    assert (totals.discounts, totals.returns) == (D("0"), D("0"))
    assert totals.net_sales == D("227.79")
    assert totals.taxes == D("41.01")
    assert totals.total_sales == D("268.80")  # what the customer paid


def discounted_order():
    # 2 × 100.00 = 200.00, discount 20.00 -> 180.00 paid for the goods, VAT inside 27.46.
    # Shipping 30.00, VAT inside 4.58. Customer paid 210.00.
    return OrderAmounts(
        taxes_included=True,
        vat_rate=VAT_18,
        lines=(
            LineAmounts(quantity=2, unit_price=D("100.00"), discount=D("20.00"), tax=D("27.46")),
        ),
        shipping=D("30.00"),
        shipping_tax=D("4.58"),
    )


def test_discount_and_shipping_without_vat():
    totals = sales_totals([discounted_order()], [])
    # Goods without VAT: 180.00 − 27.46 = 152.54. Same share without VAT for the
    # price before the discount: 200.00 × 152.54 / 180.00 = 169.488... -> 169.49
    assert totals.gross_sales == D("169.49")
    assert totals.discounts == D("16.95")  # 169.49 − 152.54
    assert totals.net_sales == D("152.54")
    assert totals.shipping == D("25.42")  # 30.00 − 4.58
    assert totals.taxes == D("32.04")  # 27.46 + 4.58
    assert totals.total_sales == D("210.00")  # 152.54 + 25.42 + 32.04


def test_a_return_reduces_net_sales_and_taxes():
    # One of the two units comes back: 90.00 returned, VAT inside 13.73.
    returned = ReturnAmounts(taxes_included=True, quantity=1, subtotal=D("90.00"), tax=D("13.73"))
    totals = sales_totals([discounted_order()], [returned])
    assert totals.returns == D("76.27")  # 90.00 − 13.73
    assert totals.net_sales == D("76.27")  # 152.54 − 76.27
    assert totals.taxes == D("18.31")  # 32.04 − 13.73
    assert totals.total_sales == D("120.00")  # 210.00 − 90.00 given back
    assert (totals.units_sold, totals.units_returned) == (2, 1)


def test_a_return_alone_counts_in_its_own_period():
    # Shopify puts a return in the period it happened, even if the sale was earlier.
    returned = ReturnAmounts(taxes_included=True, quantity=1, subtotal=D("90.00"), tax=D("13.73"))
    totals = sales_totals([], [returned])
    assert totals.orders == 0
    assert totals.net_sales == D("-76.27")
    assert totals.total_sales == D("-90.00")


def test_prices_without_vat_add_the_tax_on_top():
    # 2 × 50.00 = 100.00 + 18.00 VAT; shipping 20.00 + 3.60 VAT. Customer paid 141.60.
    order = OrderAmounts(
        taxes_included=False,
        vat_rate=VAT_18,
        lines=(LineAmounts(quantity=2, unit_price=D("50.00"), discount=D("0"), tax=D("18.00")),),
        shipping=D("20.00"),
        shipping_tax=D("3.60"),
    )
    totals = sales_totals([order], [])
    assert (totals.gross_sales, totals.net_sales, totals.shipping) == (
        D("100.00"),
        D("100.00"),
        D("20.00"),
    )
    assert totals.taxes == D("21.60")
    assert totals.total_sales == D("141.60")


def test_a_free_line_uses_the_dated_vat_rate():
    # 100% discount: nothing paid, so no tax to learn the share from. 59.00 incl. 18%
    # VAT -> 50.00 gross, and the same 50.00 as discount.
    order = OrderAmounts(
        taxes_included=True,
        vat_rate=VAT_18,
        lines=(LineAmounts(quantity=1, unit_price=D("59.00"), discount=D("59.00"), tax=D("0")),),
        shipping=D("0"),
        shipping_tax=D("0"),
    )
    totals = sales_totals([order], [])
    assert (totals.gross_sales, totals.discounts, totals.net_sales) == (
        D("50.00"),
        D("50.00"),
        D("0.00"),
    )


def test_money_stays_decimal():
    totals = sales_totals([discounted_order()], [])
    for value in (totals.gross_sales, totals.net_sales, totals.taxes, totals.total_sales):
        assert isinstance(value, D)


def test_nothing_sold_is_all_zero():
    totals = sales_totals([], [])
    assert totals.orders == 0 and totals.total_sales == D("0")
