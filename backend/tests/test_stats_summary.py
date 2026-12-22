"""Statistics screen (M-1.3): sales per product and stock per product.

Pure code, no database. Every number here was calculated by hand. The sales
definitions are the ones of app/sales/totals.py (Shopify's "Sales by product"):
  gross sales = price × quantity, before discounts   (without VAT)
  discounts                                          (without VAT)
  returns     = money given back for returned units  (without VAT)
  net sales   = gross sales − discounts − returns
"""

from decimal import Decimal as D
from uuid import uuid4

from app.sales.totals import LineAmounts, ReturnAmounts
from app.stats.summary import (
    ProductInfo,
    ProductRef,
    ReturnedLine,
    SoldLine,
    VariantStock,
    product_counts,
    sold_products,
    stock_rows,
)

VAT_18 = D("0.18")
UMBRELLA = ProductRef(
    product_id=uuid4(), platform_id="gid://shopify/Product/1", title="Umbrella", deleted=False
)
CHARGER = ProductRef(
    product_id=uuid4(), platform_id="gid://shopify/Product/2", title="Charger", deleted=False
)
LAMP = ProductRef(
    product_id=uuid4(), platform_id="gid://shopify/Product/3", title="Lamp", deleted=False
)


def sold(product, quantity, unit_price, discount, tax, taxes_included=True):
    return SoldLine(
        product=product,
        line=LineAmounts(quantity, D(unit_price), D(discount), D(tax)),
        taxes_included=taxes_included,
        vat_rate=VAT_18,
    )


def returned(product, quantity, subtotal, tax, taxes_included=True):
    return ReturnedLine(
        product=product,
        item=ReturnAmounts(taxes_included, quantity, D(subtotal), D(tax)),
    )


def deleted(title):
    # No product row for the line: no product id, only the platform's product id.
    return ProductRef(
        product_id=None, platform_id="gid://shopify/Product/9", title=title, deleted=True
    )


def test_sales_per_product_with_vat_inside_discount_and_returns():
    rows = sold_products(
        [
            # 2 × 100.00 − 20.00 discount = 180.00 paid, VAT inside 27.46.
            # Without VAT: paid 152.54; gross 200.00 × 152.54 / 180.00 = 169.488 -> 169.49;
            # discount 169.49 − 152.54 = 16.95.
            sold(UMBRELLA, 2, "100.00", "20.00", "27.46"),
            # 1 × 100.00, VAT inside 15.25 -> gross 84.75, no discount.
            sold(UMBRELLA, 1, "100.00", "0", "15.25"),
            # 1 × 59.00, VAT inside 9.00 -> gross 50.00.
            sold(CHARGER, 1, "59.00", "0", "9.00"),
            # A deleted variant, two lines with different titles: one row, the first title.
            # 23.60 − 3.60 = 20.00 and 2 × 23.60 − 7.20 = 40.00 -> gross 60.00.
            sold(deleted("Old hat"), 1, "23.60", "0", "3.60"),
            sold(deleted("Old hat (old name)"), 2, "23.60", "0", "7.20"),
        ],
        [
            # One umbrella back: 90.00 given back, VAT inside 13.73 -> 76.27.
            returned(UMBRELLA, 1, "90.00", "13.73"),
            # A lamp sold before the period, returned inside it: the return counts on
            # its own day, so the lamp has a row with only a return.
            # 118.00 given back, VAT inside 18.00 -> 100.00.
            returned(LAMP, 1, "118.00", "18.00"),
        ],
    )

    # Sorted by net sales, highest first.
    assert [r.title for r in rows] == ["Umbrella", "Old hat", "Charger", "Lamp"]
    umbrella, hat, charger, lamp = rows

    assert (umbrella.product_id, umbrella.deleted) == (UMBRELLA.product_id, False)
    assert (umbrella.units_sold, umbrella.units_returned, umbrella.net_units) == (3, 1, 2)
    assert umbrella.gross_sales == D("254.24")  # 169.49 + 84.75
    assert umbrella.discounts == D("16.95")
    assert umbrella.returns == D("76.27")
    assert umbrella.net_sales == D("161.02")  # 254.24 − 16.95 − 76.27

    assert (hat.product_id, hat.deleted) == (None, True)
    assert (hat.units_sold, hat.units_returned, hat.net_units) == (3, 0, 3)
    assert (hat.gross_sales, hat.discounts, hat.net_sales) == (D("60.00"), D("0"), D("60.00"))

    assert (charger.units_sold, charger.net_sales) == (1, D("50.00"))

    assert (lamp.units_sold, lamp.units_returned, lamp.net_units) == (0, 1, -1)
    assert (lamp.gross_sales, lamp.returns, lamp.net_sales) == (D("0"), D("100.00"), D("-100.00"))


def test_prices_without_vat_are_taken_as_they_are():
    rows = sold_products(
        # 1 × 100.00 − 10.00 discount; VAT 16.20 is added on top, so it is not inside.
        [sold(CHARGER, 1, "100.00", "10.00", "16.20", taxes_included=False)],
        # 45.00 given back, VAT 8.10 on top -> returns 45.00.
        [returned(CHARGER, 1, "45.00", "8.10", taxes_included=False)],
    )
    (charger,) = rows
    assert (charger.gross_sales, charger.discounts, charger.returns) == (
        D("100.00"),
        D("10.00"),
        D("45.00"),
    )
    assert charger.net_sales == D("45.00")  # 100.00 − 10.00 − 45.00


def test_same_net_sales_sorted_by_title():
    b = ProductRef(product_id=uuid4(), platform_id="b", title="B", deleted=False)
    a = ProductRef(product_id=uuid4(), platform_id="a", title="A", deleted=False)
    rows = sold_products([sold(b, 1, "11.80", "0", "1.80"), sold(a, 1, "11.80", "0", "1.80")], [])
    assert [r.title for r in rows] == ["A", "B"]  # both 10.00


def test_product_deleted_from_the_store_keeps_its_id():
    # We still have the product row (deleted_at set), so it is grouped by its id
    # and marked deleted.
    gone = ProductRef(
        product_id=uuid4(), platform_id="gid://shopify/Product/7", title="Gone", deleted=True
    )
    (row,) = sold_products([sold(gone, 1, "11.80", "0", "1.80")], [])
    assert (row.product_id, row.deleted, row.net_sales) == (gone.product_id, True, D("10.00"))


def test_no_sales_no_rows():
    assert sold_products([], []) == []


def stock_example():
    umbrella, charger, gift, bag, empty = (uuid4() for _ in range(5))
    products = [
        ProductInfo(umbrella, "Umbrella", "ACTIVE"),
        ProductInfo(charger, "Charger", "ACTIVE"),
        ProductInfo(gift, "Gift card", "DRAFT"),
        ProductInfo(bag, "Bag", "ARCHIVED"),
        ProductInfo(empty, "Zero", "DRAFT"),
    ]
    variants = [
        # available = all locations together
        VariantStock(umbrella, tracked=True, available=5),
        VariantStock(umbrella, tracked=True, available=0),
        VariantStock(umbrella, tracked=True, available=-2),  # oversold
        VariantStock(charger, tracked=True, available=0),
        VariantStock(gift, tracked=False, available=0),  # stock not counted by the platform
        VariantStock(bag, tracked=True, available=-1),
        VariantStock(bag, tracked=True, available=0),
    ]
    return products, variants


def test_stock_per_product():
    rows = stock_rows(*stock_example())

    # Sorted by title.
    assert [r.title for r in rows] == ["Bag", "Charger", "Gift card", "Umbrella", "Zero"]
    bag, charger, gift, umbrella, empty = rows

    # 5 + 0 − 2 = 3 available; two of three variants at 0 or below.
    assert (umbrella.variants, umbrella.tracked_variants) == (3, 3)
    assert (umbrella.available, umbrella.out_of_stock_variants) == (3, 2)
    assert umbrella.status == "ACTIVE"

    assert (charger.available, charger.out_of_stock_variants) == (0, 1)
    assert (bag.available, bag.out_of_stock_variants) == (-1, 2)  # −1 + 0

    # Nothing tracked: the available number is unknown, not 0.
    assert (gift.variants, gift.tracked_variants, gift.available) == (1, 0, None)
    assert gift.out_of_stock_variants == 0
    assert (empty.variants, empty.available) == (0, None)


def test_product_counts():
    counts = product_counts(stock_rows(*stock_example()))
    assert (counts.total, counts.active, counts.draft, counts.archived) == (5, 2, 2, 1)
    # Out of stock: every tracked variant at 0 or below -> Charger and Bag.
    # Not the umbrella (one variant has 5), not the gift card or Zero (nothing tracked).
    assert counts.out_of_stock == 2
