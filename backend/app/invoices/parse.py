"""From an invoice's text to proposed lines. Pure: no database, no OCR.

Only a simple layout is understood (plan, S-4.2): a description, then quantity, unit
price and line total. On a Hebrew page the OCR may give the columns in visual order,
the numbers first: total, unit price, quantity, description. A line without all three
numbers is not proposed, because nothing could check what was read.

needs_check: quantity x unit price differs from the line total by more than 0.01, so
something was misread (or the line has a discount). Every line, checked or not, waits
for the owner.

Prices are taken as written; invoices show them without VAT (Claude's call).
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from itertools import islice

MAX_LINES = 200
MAX_DESCRIPTION = 300
TOLERANCE = Decimal("0.01")

# Invisible direction marks that right-to-left text carries.
BIDI = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
CURRENCY = re.compile('₪|ש"ח|ש״ח|\\bNIS\\b|\\bILS\\b', re.IGNORECASE)
# 1,250.00 | 40.00 | 10 | 15,50. At most 12 digits: it must fit numeric(18, 4).
NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,12})(?:\.\d{1,4})?|\d{1,12},\d{2}", re.ASCII)
# Summary rows of an invoice, not products.
TOTALS = re.compile('^(סה"כ|סה״כ|סהכ|סך|מע"מ|מע״מ|לתשלום|total|subtotal|vat)(?!\\w)', re.IGNORECASE)


@dataclass(frozen=True)
class ParsedLine:
    description: str
    quantity: Decimal
    unit_cost: Decimal
    line_total: Decimal
    needs_check: bool


def number(token: str) -> Decimal | None:
    if not NUMBER.fullmatch(token):
        return None
    if re.fullmatch(r"\d+,\d{2}", token):  # a decimal comma: 15,50
        return Decimal(token.replace(",", "."))
    return Decimal(token.replace(",", ""))


def parse_line(raw: str) -> ParsedLine | None:
    # Control characters (and table borders) become spaces; Postgres refuses NUL.
    clean = CURRENCY.sub(" ", BIDI.sub("", raw))
    tokens = "".join(c if c.isprintable() and c != "|" else " " for c in clean).split()
    if len(tokens) < 4:
        return None
    last = [number(t) for t in tokens[-3:]]
    first = [number(t) for t in tokens[:3]]
    if None not in last:
        quantity, unit_cost, total = last
        words = tokens[:-3]
    elif None not in first:  # right-to-left order
        total, unit_cost, quantity = first
        words = tokens[3:]
    else:
        return None
    description = " ".join(words)
    if quantity <= 0 or not any(c.isalpha() for c in description) or TOTALS.match(description):
        return None
    return ParsedLine(
        description[:MAX_DESCRIPTION],
        quantity,
        unit_cost,
        total,
        needs_check=abs(quantity * unit_cost - total) > TOLERANCE,
    )


def invoice_lines(text: str) -> list[ParsedLine]:
    parsed = (parse_line(raw) for raw in text.splitlines())
    # Stops reading once there are enough lines: a 5 MB file is not parsed to the end.
    return list(islice((line for line in parsed if line is not None), MAX_LINES))
