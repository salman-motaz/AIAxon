"""Cleaning the Online Retail II dataset before the backtest (S-2.2).

The rows are (invoice, stock code, description, quantity, time, price,
customer id, country), as in the dataset's spreadsheet.
"""

from datetime import date, datetime
from decimal import Decimal as D

from scripts.online_retail import clean, product_id, variant_id


def row(invoice, code, qty, when, price=1.0, customer=100.0):
    return (invoice, code, "ITEM", qty, when, price, customer, "United Kingdom")


T1 = datetime(2010, 3, 1, 10, 0)
T2 = datetime(2010, 3, 5, 15, 30)


def test_a_sale_becomes_a_sale_line_on_its_day():
    data = clean([row("500001", "85123A", 6, T1, price=2.55)])
    (sale,) = data.sales
    assert (sale.day, sale.quantity, sale.net_sales) == (date(2010, 3, 1), 6, D("15.30"))
    assert sale.variant_id == variant_id("85123A")
    (variant,) = data.variants
    # 85123A and 85123B are two variants (e.g. colours) of product 85123.
    assert variant.product_id == product_id("85123")
    assert variant.first_day == date(2010, 3, 1)


def test_postage_fees_and_manual_lines_are_not_products():
    data = clean(
        [
            row("500001", "POST", 1, T1, price=18.0),
            row("500001", "M", 1, T1),
            row("500001", "BANK CHARGES", 1, T1),
            row("500001", "gift_0001_20", 1, T1),
            row("500001", "22423", 2, T1),
        ]
    )
    assert [s.variant_id for s in data.sales] == [variant_id("22423")]


def test_lines_without_a_positive_quantity_or_price_are_dropped():
    # Stock fixes ("damaged", "lost") are written as invoices with price 0.
    data = clean([row("500001", "22423", -5, T1, price=0.0), row("500002", "22423", 3, T1, 0.0)])
    assert data.sales == []


def test_an_order_cancelled_in_full_never_happened():
    # The dataset's largest "sale" (80,995 units) was cancelled the same day.
    # Counting it as demand would wreck any forecast of that product.
    data = clean(
        [
            row("581483", "23843", 80995, T1, customer=16446.0),
            row("C581484", "23843", -80995, T1, customer=16446.0),
        ]
    )
    assert data.sales == [] and data.returns == []
    assert data.cancelled_sales == 1


def test_a_partial_cancellation_is_a_return_on_its_own_day():
    data = clean(
        [
            row("500001", "22423", 10, T1, price=3.0),
            row("C500009", "22423", -4, T2, price=3.0),
        ]
    )
    assert sum(s.quantity for s in data.sales) == 10
    (ret,) = data.returns
    assert (ret.day, ret.quantity, ret.value) == (date(2010, 3, 5), 4, D("12.00"))


def test_a_cancellation_by_another_customer_does_not_erase_a_sale():
    data = clean(
        [
            row("500001", "22423", 12, T1, customer=1.0),
            row("C500009", "22423", -12, T2, customer=2.0),
        ]
    )
    assert len(data.sales) == 1 and len(data.returns) == 1


def test_a_cancellation_more_than_30_days_later_is_a_return():
    later = datetime(2010, 4, 15, 9, 0)
    data = clean([row("500001", "22423", 12, T1), row("C500009", "22423", -12, later)])
    assert len(data.sales) == 1 and len(data.returns) == 1
