"""Reads the Online Retail II dataset and cleans it into our own sale lines (S-2.2).

Online Retail II (UCI, CC BY 4.0): every sale line of one UK online gift shop,
Dec 2009 - Dec 2011. Development and measurement only, never shown as a real
store (intent §9.1). Download: `make dataset`.

The cleaned lines are the same SaleLine / ReturnLine / VariantInfo the real
stores get from Shopify, so the backtest builds its daily sales with the same
code (app/sales/daily.py), stock-out and closed-day marks included.

Cleaning, and why:
- Only real products: stock codes that start with 5 digits. POST, DOT
  (postage), M (manual), BANK CHARGES, gift vouchers etc. are not demand.
- Lines with quantity or price 0 or below are stock fixes ("damaged"), not sales.
- An invoice starting with "C" is a cancellation. If it takes back a whole
  sale line (same product, same customer, same quantity, within 30 days), the
  sale never happened and both are dropped: the dataset's two largest "sales"
  (80,995 and 74,215 units) were cancelled the same day. Otherwise it is a
  return on its own day, as Shopify reports it.
- The spreadsheet has one sheet per year and the second repeats 1-9 Dec 2010:
  each sheet is read only up to where the next one starts.
The customer number is used only to match a cancellation to its sale and is
never kept (no customer data, intent §14).
"""

from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, UUID, uuid5

from app.sales.daily import ReturnLine, SaleLine, VariantInfo

CANCEL_WITHIN_DAYS = 30

# (invoice, stock code, description, quantity, time, price, customer id, country)
Row = tuple[object, object, object, int, datetime, float, float | None, object]


def variant_id(code: str) -> UUID:
    """A stock code like 85123A is one variant (e.g. a colour)."""
    return uuid5(NAMESPACE_URL, f"online-retail-ii/variant/{code}")


def product_id(code: str) -> UUID:
    """Its first 5 digits (85123) are the product."""
    return uuid5(NAMESPACE_URL, f"online-retail-ii/product/{code[:5]}")


@dataclass
class CleanData:
    sales: list[SaleLine] = field(default_factory=list)
    returns: list[ReturnLine] = field(default_factory=list)
    variants: list[VariantInfo] = field(default_factory=list)
    cancelled_sales: int = 0  # sale lines dropped because they were cancelled in full


def clean(rows: Iterable[Row]) -> CleanData:
    sales: list[tuple[str, SaleLine, object]] = []  # (code, line, customer)
    cancels = []
    for invoice, code, _description, quantity, when, price, customer, _country in rows:
        code = str(code)
        if not code[:5].isdigit() or not price or price <= 0:
            continue
        price = Decimal(str(price))
        if str(invoice).startswith("C"):
            cancels.append((code, when.date(), -quantity, price, customer))
        elif quantity > 0:
            line = SaleLine(variant_id(code), when.date(), str(invoice), quantity, price * quantity)
            sales.append((code, line, customer))

    # Which sale lines were cancelled in full?
    open_sales = defaultdict(list)  # (code, customer, quantity) -> indexes into sales
    for n, (code, line, customer) in enumerate(sales):
        if customer is not None:
            open_sales[code, customer, line.quantity].append(n)
    dropped: set[int] = set()
    data = CleanData()
    for code, day, quantity, price, customer in cancels:
        if quantity <= 0:
            continue
        match = None
        if customer is not None:
            for n in open_sales.get((code, customer, quantity), []):
                sale_day = sales[n][1].day
                if n not in dropped and sale_day <= day <= sale_day + timedelta(CANCEL_WITHIN_DAYS):
                    match = n  # the latest matching sale before the cancellation
        if match is not None:
            dropped.add(match)
            data.cancelled_sales += 1
        else:
            data.returns.append(ReturnLine(variant_id(code), day, quantity, price * quantity))

    first_sale: dict[str, date] = {}
    for n, (code, line, _customer) in enumerate(sales):
        if n in dropped:
            continue
        data.sales.append(line)
        if code not in first_sale or line.day < first_sale[code]:
            first_sale[code] = line.day
    data.variants = [
        VariantInfo(variant_id(code), product_id(code), first_day=day)
        for code, day in sorted(first_sale.items())
    ]
    return data


def read_rows(path: str) -> Iterator[Row]:
    """All rows of the spreadsheet, each day once (see the sheet overlap above)."""
    from openpyxl import load_workbook  # development-only dependency

    book = load_workbook(path, read_only=True)
    sheets = book.worksheets
    starts = [next(sheet.iter_rows(min_row=2, max_row=2, values_only=True))[4] for sheet in sheets]
    for n, sheet in enumerate(sheets):
        until = starts[n + 1].date() if n + 1 < len(sheets) else None
        for row in sheet.iter_rows(min_row=2, values_only=True):
            if until is None or row[4].date() < until:
                yield row
