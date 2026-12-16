"""The LLM never invents a number (intent §3): every number in a text must be one
the code gave it. This module is pure (no database, network or clock), so the rule
is tested in CI.

What it checks: every number written with digits, in Western (0-9),
Arabic-Indic (٠-٩) or Persian (۰-۹) digits, with or without thousands commas
(, or ٬), a decimal part (. or ٫), a leading dot (".5") or an exponent ("1e5").
Values are compared, so "66.00" equals 66. Signs are ignored on both sides:
"-5" in the text matches an allowed -5 or 5.

What it does NOT catch:
- Numbers written as words ("four", "ארבעה", "أربعة"), and digits that are not
  plain digits: superscripts ("²") or circled ("①").
- Unusual separators are read as several numbers, each checked on its own:
  "99,15" (European decimal) is 99 and 15, "1.234.5" is 1.234 and 5.
- Meaning: dates, times and percentages are checked as plain numbers. So the code
  must pass every number it wants shown, as it will be written: 18 for "18%"
  (not 0.18), 16 and 12 for "16/12".
"""

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

# Arabic-Indic and Persian digits -> ASCII, so "٦٦" and "۶۶" are read as 66.
# Also the Arabic decimal point ٫ and thousands separator ٬, so "٦٦٫٥" is 66.5.
_TO_ASCII = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٫٬", "01234567890123456789.,")

# "1,234.50", "66", "99.15", ".5" or "1e5". A dot must be followed by a digit, so
# the period at the end of "Order 66." is not part of the number. Digits glued to
# letters ("A12") still count: strict on purpose.
_NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?")


def numbers_in(text: str) -> list[Decimal]:
    """Every number written with digits in `text`, in order."""
    # A minus sign is ignored: we compare magnitudes ("dropped by 5" and "-5" are the same 5).
    return [Decimal(m.replace(",", "")) for m in _NUMBER.findall(text.translate(_TO_ASCII))]


def invented_numbers(text: str, allowed: Iterable[Decimal | int | str]) -> list[Decimal]:
    """The numbers in `text` that are not in `allowed`, in order, each once."""
    allowed_values = [_allowed_value(value) for value in allowed]

    invented: list[Decimal] = []
    for number in numbers_in(text):
        # `in` compares Decimal by value: Decimal("66.00") == Decimal("66").
        if number not in allowed_values and number not in invented:
            invented.append(number)
    return invented


def _allowed_value(value: Decimal | int | str) -> Decimal:
    """One allowed number as a positive Decimal (signs are ignored, like in the text)."""
    # bool is a kind of int in Python (True == 1): refuse it, it is surely a mistake.
    if isinstance(value, float | bool):
        raise TypeError(f"numbers are never float or bool: pass Decimal, int or str, not {value!r}")
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"not a plain number: {value!r}") from None
    if not number.is_finite():
        raise ValueError(f"not a plain number: {value!r}")
    return abs(number)
