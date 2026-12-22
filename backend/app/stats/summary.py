"""Sales per product and stock per product, for the statistics screen (M-1.3).

Sales per product use the same definitions as app/sales/totals.py (Shopify's
"Sales by product" report), so the owner can compare them with Shopify:
line_without_vat and return_without_vat are reused, not written again.

Pure code: no database, network or clock (intent §14 rule 3). The route loads
the rows and passes them in; amounts come back unrounded and are rounded to
0.01 only when they are shown.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.sales.totals import LineAmounts, ReturnAmounts, line_without_vat, return_without_vat

ZERO = Decimal("0")


@dataclass(frozen=True)
class ProductRef:
    """Which product a sold or returned line belongs to."""

    product_id: UUID | None  # None when we have no product row for the line at all
    platform_id: str | None  # the platform's product id, kept on the order line
    title: str
    deleted: bool  # deleted from the store, or unknown to us


@dataclass(frozen=True)
class SoldLine:
    product: ProductRef
    line: LineAmounts
    taxes_included: bool  # of the line's order
    vat_rate: Decimal  # on the sale date (see line_without_vat)


@dataclass(frozen=True)
class ReturnedLine:
    product: ProductRef
    item: ReturnAmounts


@dataclass
class ProductSales:
    product_id: UUID | None
    title: str
    deleted: bool
    units_sold: int = 0
    units_returned: int = 0
    gross_sales: Decimal = ZERO
    discounts: Decimal = ZERO
    returns: Decimal = ZERO

    @property
    def net_units(self) -> int:
        return self.units_sold - self.units_returned

    @property
    def net_sales(self) -> Decimal:
        return self.gross_sales - self.discounts - self.returns


def product_key(product: ProductRef):
    # A product we know is grouped by its id. A line with no product row has no id, so
    # its lines are grouped by the platform's product id (or the title if even that is
    # missing, e.g. a custom line typed in by hand).
    if product.product_id is not None:
        return ("id", product.product_id)
    return ("deleted", product.platform_id or product.title)


def sold_products(sold: Iterable[SoldLine], returned: Iterable[ReturnedLine]) -> list[ProductSales]:
    """One row per product with a sale or a return, highest net sales first.

    A return counts on its own day (like Shopify), so a product can have a row with
    only a return in it.
    """
    rows: dict[tuple, ProductSales] = {}

    def row_for(product: ProductRef) -> ProductSales:
        key = product_key(product)
        if key not in rows:  # the first line seen gives the title
            rows[key] = ProductSales(
                product_id=product.product_id, title=product.title, deleted=product.deleted
            )
        return rows[key]

    for s in sold:
        row = row_for(s.product)
        gross, discount = line_without_vat(s.line, s.taxes_included, s.vat_rate)
        row.gross_sales += gross
        row.discounts += discount
        row.units_sold += s.line.quantity

    for r in returned:
        row = row_for(r.product)
        row.returns += return_without_vat(r.item)
        row.units_returned += r.item.quantity

    return sorted(rows.values(), key=lambda row: (-row.net_sales, row.title))


@dataclass(frozen=True)
class ProductInfo:
    product_id: UUID
    title: str
    status: str  # ACTIVE / DRAFT / ARCHIVED


@dataclass(frozen=True)
class VariantStock:
    product_id: UUID
    tracked: bool  # does the platform count this variant's stock?
    available: int  # all locations together


@dataclass(frozen=True)
class StockRow:
    product_id: UUID
    title: str
    status: str
    variants: int
    tracked_variants: int
    available: int | None  # None: no variant is tracked, so the stock is unknown
    out_of_stock_variants: int  # tracked variants at 0 or below


def stock_rows(products: Iterable[ProductInfo], variants: Iterable[VariantStock]) -> list[StockRow]:
    """One row per product, sorted by title."""
    by_product: dict[UUID, list[VariantStock]] = {}
    for v in variants:
        by_product.setdefault(v.product_id, []).append(v)

    rows = []
    for p in products:
        its_variants = by_product.get(p.product_id, [])
        tracked = [v for v in its_variants if v.tracked]
        rows.append(
            StockRow(
                product_id=p.product_id,
                title=p.title,
                status=p.status,
                variants=len(its_variants),
                tracked_variants=len(tracked),
                # An untracked variant's number means nothing, so never add it in
                # (intent §12.4: no guessing). Nothing tracked -> unknown, not 0.
                available=sum(v.available for v in tracked) if tracked else None,
                out_of_stock_variants=sum(1 for v in tracked if v.available <= 0),
            )
        )
    return sorted(rows, key=lambda row: (row.title, str(row.product_id)))


@dataclass(frozen=True)
class ProductCounts:
    total: int
    active: int
    draft: int
    archived: int
    out_of_stock: int


def is_out_of_stock(row: StockRow) -> bool:
    # Every tracked variant is at 0 or below; a product with nothing tracked is unknown.
    return row.tracked_variants > 0 and row.out_of_stock_variants == row.tracked_variants


def product_counts(rows: Iterable[StockRow]) -> ProductCounts:
    rows = list(rows)
    return ProductCounts(
        total=len(rows),
        active=sum(1 for r in rows if r.status == "ACTIVE"),
        draft=sum(1 for r in rows if r.status == "DRAFT"),
        archived=sum(1 for r in rows if r.status == "ARCHIVED"),
        out_of_stock=sum(1 for r in rows if is_out_of_stock(r)),
    )
