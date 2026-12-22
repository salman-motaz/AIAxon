"""Sales totals with the same definitions as Shopify's sales reports, so our
synced data can be checked against Shopify (S-1.3 Done-when).

  gross sales = price × quantity, before discounts   (without VAT)
  discounts   = all discounts                        (without VAT)
  returns     = money given back for returned units  (without VAT)
  net sales   = gross sales − discounts − returns
  shipping    = shipping charged                     (without VAT)
  taxes       = VAT charged − VAT given back
  total sales = net sales + shipping + taxes

A sale counts on the day it happened and a return on the day it happened
(Shopify does the same), so the caller passes the orders and the returns of
one period separately.

Pure code: no database, network or clock (intent §14 rule 3).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.money.vat import money, without_vat

ZERO = Decimal("0")


@dataclass(frozen=True)
class LineAmounts:
    quantity: int
    unit_price: Decimal  # before discounts; VAT inside if the order's taxes_included
    discount: Decimal  # all discounts on the line together
    tax: Decimal  # VAT on the line, as the platform computed it


@dataclass(frozen=True)
class OrderAmounts:
    taxes_included: bool  # do the prices include VAT?
    vat_rate: Decimal  # rate on the sale date; used only when a line is free (see below)
    lines: tuple[LineAmounts, ...]
    shipping: Decimal
    shipping_tax: Decimal


@dataclass(frozen=True)
class ReturnAmounts:
    taxes_included: bool
    quantity: int
    subtotal: Decimal  # money given back for the units (VAT inside if taxes_included)
    tax: Decimal


@dataclass(frozen=True)
class SalesTotals:
    orders: int
    units_sold: int
    units_returned: int
    gross_sales: Decimal
    discounts: Decimal
    returns: Decimal
    net_sales: Decimal
    shipping: Decimal
    taxes: Decimal
    total_sales: Decimal


def line_without_vat(line: LineAmounts, taxes_included: bool, vat_rate: Decimal):
    """(gross, discount) of one line, both without VAT."""
    gross = line.unit_price * line.quantity
    if not taxes_included:
        return gross, line.discount
    paid = gross - line.discount  # what the customer paid for this line, VAT inside
    paid_without_vat = paid - line.tax
    if paid > 0:
        # The price before the discount loses the same share of VAT as what was paid.
        gross_without_vat = money(gross * paid_without_vat / paid)
    else:
        # A free line has no tax to learn the share from: use the dated VAT rate.
        gross_without_vat = without_vat(gross, vat_rate)
    # The discount is the rest, so gross − discount is exactly what was paid without VAT.
    return gross_without_vat, gross_without_vat - paid_without_vat


def return_without_vat(item: ReturnAmounts) -> Decimal:
    """Money given back for the returned units, without VAT."""
    return item.subtotal - (item.tax if item.taxes_included else ZERO)


def sales_totals(orders: Iterable[OrderAmounts], returns: Iterable[ReturnAmounts]) -> SalesTotals:
    orders = list(orders)
    returns = list(returns)
    gross = discounts = shipping = taxes = ZERO
    units_sold = 0
    for order in orders:
        for line in order.lines:
            line_gross, line_discount = line_without_vat(line, order.taxes_included, order.vat_rate)
            gross += line_gross
            discounts += line_discount
            taxes += line.tax
            units_sold += line.quantity
        taxes += order.shipping_tax
        shipping += order.shipping - (order.shipping_tax if order.taxes_included else ZERO)

    returned = ZERO
    units_returned = 0
    for item in returns:
        returned += return_without_vat(item)
        taxes -= item.tax
        units_returned += item.quantity

    net = gross - discounts - returned
    return SalesTotals(
        orders=len(orders),
        units_sold=units_sold,
        units_returned=units_returned,
        gross_sales=gross,
        discounts=discounts,
        returns=returned,
        net_sales=net,
        shipping=shipping,
        taxes=taxes,
        total_sales=net + shipping + taxes,
    )
