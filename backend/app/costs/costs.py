"""Purchase costs, the pure part (M-1.4): no database, network or clock (intent §14
rule 3), so every rule here is tested with hand-written values.

A purchase cost is what the store pays for one unit of a variant, WITHOUT VAT, in
the store's currency. Money is Decimal, never float.

- parse_cost: the text an owner typed (or a CSV cell) -> Decimal, or a CostError code.
- cost_on: the cost on a given moment, from the cost history. None = no cost known,
  and we never guess one (intent §7).
- read_costs_csv: a costs file from Excel / Google Sheets -> the costs to save, or
  the errors with their spreadsheet line numbers.

Error codes are short words, not sentences: the website translates them (i18n).
"""

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from uuid import UUID

# NUMERIC(18, 4) holds up to 14 digits before the point, so 10**14 does not fit.
MAX_COST = Decimal(10) ** 14
MAX_CSV_ROWS = 5000  # far more than a small shop has; keeps one upload quick

# Digits 0-9 only (re.ASCII: \d would also accept Arabic-Indic digits), an optional
# point with digits after it. No sign, no comma, no currency symbol, no "1e3".
NUMBER = re.compile(r"[0-9]+(\.[0-9]+)?", re.ASCII)


class CostError(ValueError):
    """A cost that cannot be saved. `code` says why, e.g. "negative"."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


# Arabic-Indic (٠-٩) and Persian (۰-۹) digits -> 0-9, and the Arabic decimal mark "٫"
# -> ".": what a phone keyboard in Arabic types.
LOCAL_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫", "01234567890123456789.")


def normalize_cost(typed: str) -> str:
    """Accept what owners really type: local digits, and a single "," as the decimal
    point (Excel in many countries writes 85,50). "1,234.00" keeps both marks, so it
    is still refused: we never guess which one is the decimal point."""
    typed = typed.strip().translate(LOCAL_DIGITS)
    if typed.count(",") == 1 and "." not in typed:
        typed = typed.replace(",", ".")
    return typed


def parse_cost(typed: str) -> Decimal:
    """ "85.50" -> Decimal("85.50"). At most 2 decimals (agorot / cents), never negative."""
    typed = normalize_cost(typed)
    if not typed:
        raise CostError("empty")
    if typed.startswith("-") and NUMBER.fullmatch(typed[1:]):
        raise CostError("negative")
    match = NUMBER.fullmatch(typed)
    if not match:
        raise CostError("invalid")
    decimals = match.group(1)  # ".50" or None
    if decimals and len(decimals) - 1 > 2:
        # Refused, not rounded: rounding someone's money quietly would hide a typo.
        raise CostError("too_many_decimals")
    cost = Decimal(typed)
    if cost >= MAX_COST:
        raise CostError("too_large")
    return cost


def cost_text(cost: Decimal) -> str:
    """The cost as text for the website: every digit kept, at least 2 decimals.

    Decimal("85.0000") -> "85.00", Decimal("12.3456") -> "12.3456". A cost from
    Shopify may have more than 2 decimals; it is shown as it is, never rounded.
    """
    exact = cost.normalize()  # drops trailing zeros: 85.5000 -> 85.5, 100 -> 1E+2
    if exact.as_tuple().exponent > -2:
        exact = exact.quantize(Decimal("0.01"))  # adds zeros only, so nothing is rounded
    return f"{exact:f}"  # :f writes plain digits, never "1E+2"


# ---- Cost on a date ------------------------------------------------------------


@dataclass(frozen=True)
class CostPeriod:
    """One row of a variant's cost history.

    The cost applies from valid_from (included) to valid_to (not included).
    valid_from None = from the start (the first cost we learned also covers earlier
    sales); valid_to None = still the current cost.
    """

    cost: Decimal
    valid_from: datetime | None
    valid_to: datetime | None


def cost_on(moment: datetime, periods: list[CostPeriod]) -> Decimal | None:
    """The cost that applied at `moment`, or None if no period covers it (no cost)."""
    for period in periods:
        started = period.valid_from is None or period.valid_from <= moment
        not_ended = period.valid_to is None or moment < period.valid_to
        if started and not_ended:
            return period.cost
    return None


# ---- Reading a costs CSV file --------------------------------------------------


@dataclass(frozen=True)
class CsvError:
    line: int | None  # the row number as a spreadsheet shows it (header = 1); None = whole file
    code: str


@dataclass
class CsvResult:
    costs: list[tuple[UUID, Decimal]] = field(default_factory=list)  # what to save
    skipped: int = 0  # rows with an empty cost: left as they are
    errors: list[CsvError] = field(default_factory=list)  # if any, save nothing


# Characters our template puts an apostrophe before (formula guard, see routes.py).
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def unguard(cell: str) -> str:
    """Remove the apostrophe our own template adds before "=...", "-..." etc."""
    if len(cell) > 1 and cell[0] == "'" and cell[1] in FORMULA_START:
        return cell[1:]
    return cell


def read_costs_csv(data: bytes, variants: list[tuple[UUID, str | None]]) -> CsvResult:
    """Read a costs file. `variants` are the store's variants as (id, sku).

    Columns are found by their header name (any order, any letter case): "cost" and
    at least one of "variant_id" / "sku". Other columns (product, variant) are only
    there to help the owner and are ignored.
    """
    result = CsvResult()
    try:
        # "utf-8-sig" also removes the BOM that Excel puts at the start of the file.
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            # Excel's plain "CSV" on a Hebrew Windows saves in cp1255, not UTF-8.
            text = data.decode("cp1255")
        except UnicodeDecodeError:
            result.errors.append(CsvError(None, "encoding"))
            return result

    # Excel in many countries saves with ";" (where "," is the decimal point).
    # The header line tells which one this file uses.
    header_line = text.split("\n", 1)[0]
    delimiter = ";" if header_line.count(";") > header_line.count(",") else ","
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error:  # e.g. one huge cell: a broken file, not a server error
        result.errors.append(CsvError(None, "invalid_file"))
        return result

    header = [name.strip().lower() for name in rows[0]] if rows else []
    if "cost" not in header or not ({"variant_id", "sku"} & set(header)):
        result.errors.append(CsvError(1, "header"))
        return result
    data_rows = rows[1:]
    if len(data_rows) > MAX_CSV_ROWS:
        result.errors.append(CsvError(None, "too_many_rows"))
        return result

    known_ids = {variant_id for variant_id, _ in variants}
    ids_by_sku: dict[str, list[UUID]] = {}
    for variant_id, sku in variants:
        if sku and sku.strip():
            ids_by_sku.setdefault(sku.strip(), []).append(variant_id)

    def cell(row: list[str], name: str) -> str:
        # A short row (Excel drops empty cells at the end) counts as empty cells.
        if name not in header:
            return ""
        index = header.index(name)
        return row[index].strip() if index < len(row) else ""

    seen: set[UUID] = set()
    for line, row in enumerate(data_rows, start=2):  # line 1 is the header
        if not any(value.strip() for value in row):
            continue  # a completely empty line: not even counted
        cost_cell = cell(row, "cost")
        if not cost_cell:
            result.skipped += 1  # no cost typed: nothing to change for this variant
            continue

        # Which variant? The id if it is filled in (exact, from our template), else the sku.
        variant_id, error = None, None
        id_cell = cell(row, "variant_id")
        if id_cell:
            try:
                variant_id = UUID(id_cell)
            except ValueError:
                pass  # not an id at all: not found, like an unknown one
            if variant_id not in known_ids:  # also another store's variant: not found
                error = "not_found"
        else:
            matches = ids_by_sku.get(unguard(cell(row, "sku")), [])
            if len(matches) == 1:
                variant_id = matches[0]
            else:
                error = "sku_ambiguous" if matches else "not_found"
        if error is None:
            try:
                cost = parse_cost(cost_cell)
            except CostError as bad:
                error = bad.code
        if error is None and variant_id in seen:
            error = "duplicate"  # two costs for one variant: which one is right? Ask.

        if error:
            result.errors.append(CsvError(line, error))
        else:
            seen.add(variant_id)
            result.costs.append((variant_id, cost))
    return result
