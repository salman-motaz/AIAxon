"""VAT (מע״מ) as a dated setting, never a constant (intent §3).

The rates live in the table core.vat_rates (one row per country and start
date). This module is pure: it gets the rates as a list, so it is tested with
hand-calculated numbers and no database.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

AGORA = Decimal("0.01")


@dataclass(frozen=True)
class VatRate:
    valid_from: date
    rate: Decimal  # 0.18 = 18%


def money(value: Decimal) -> Decimal:
    """Round to agorot (0.01), half up, like a receipt."""
    return value.quantize(AGORA, rounding=ROUND_HALF_UP)


def rate_on(day: date, rates: Sequence[VatRate]) -> Decimal:
    """The rate in force on `day`: the latest one that started on or before it."""
    started = [r for r in rates if r.valid_from <= day]
    if not started:
        # Never guess a rate (intent §12.4): an unknown period is an error.
        raise LookupError(f"no VAT rate known for {day}")
    return max(started, key=lambda r: r.valid_from).rate


def vat_inside(gross: Decimal, rate: Decimal) -> Decimal:
    """The VAT part of a price that includes VAT: 117.00 at 18% -> 17.85."""
    return money(gross * rate / (1 + rate))


def without_vat(gross: Decimal, rate: Decimal) -> Decimal:
    """117.00 incl. 18% -> 99.15. Computed as gross − VAT, so the parts always add up."""
    return gross - vat_inside(gross, rate)
