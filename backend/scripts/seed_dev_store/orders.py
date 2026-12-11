"""Plan the test orders: which products sell on which day, with exact money.

Pure code (no network, no clock): the same arguments always give the same
orders, so the plan can be tested and a stopped run can be resumed.
"""

import random
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from scripts.seed_dev_store.catalog import Product

STORE_TZ = ZoneInfo("Asia/Jerusalem")
CENT = Decimal("0.01")

# The seeded history ends on this day. Fixed, so every run plans the same orders.
HISTORY_END = date(2026, 12, 10)

# Israeli VAT by start date (a dated setting, never a constant: intent §3).
VAT_RATES = (
    (date(2025, 1, 1), Decimal("0.18")),
    (date(2015, 10, 1), Decimal("0.17")),
)

SHIPPING_PRICE = Decimal("29.90")  # VAT included
FREE_SHIPPING_FROM = Decimal("199.00")

# Fewer orders on Friday and Saturday (Shabbat).
WEEKDAY_WEIGHT = {4: 0.7, 5: 0.3}  # Monday = 0


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def vat_rate_on(day: date) -> Decimal:
    for start, rate in VAT_RATES:
        if day >= start:
            return rate
    raise ValueError(f"no VAT rate known for {day}")


def vat_included_in(gross: Decimal, rate: Decimal) -> Decimal:
    """The VAT part of a price that includes VAT: 117.00 at 18% -> 17.85."""
    return money(gross * rate / (1 + rate))


@dataclass(frozen=True)
class OrderLine:
    product: Product
    quantity: int

    @property
    def total(self) -> Decimal:
        return money(self.product.price * self.quantity)


@dataclass(frozen=True)
class PlannedOrder:
    number: int  # 1..N in time order; becomes the tag seed-order-NNNN
    processed_at: datetime  # UTC
    lines: tuple[OrderLine, ...]

    @property
    def tag(self) -> str:
        return f"seed-order-{self.number:04d}"

    @property
    def vat_rate(self) -> Decimal:
        return vat_rate_on(self.processed_at.astimezone(STORE_TZ).date())

    @property
    def subtotal(self) -> Decimal:
        return sum((line.total for line in self.lines), Decimal("0.00"))

    @property
    def shipping(self) -> Decimal:
        return Decimal("0.00") if self.subtotal >= FREE_SHIPPING_FROM else SHIPPING_PRICE

    @property
    def total(self) -> Decimal:
        return self.subtotal + self.shipping


def sales_weight(product: Product, day: date, end: date, months_back: int) -> float:
    """How likely this product sells on this day."""
    if product.stopped_selling_days and day > end - timedelta(days=product.stopped_selling_days):
        return 0.0
    season = product.months.get(day.month, 0.05)
    trend = product.trend ** (6 - months_back)  # = 1 six months ago; above / below it on each side
    return product.popularity * season * trend


def plan_orders(
    products: tuple[Product, ...],
    count: int,
    end: date = HISTORY_END,
    days: int = 365,
    seed: int = 2026,
) -> list[PlannedOrder]:
    rng = random.Random(seed)
    all_days = [end - timedelta(days=offset) for offset in range(days)]

    weights_by_day = {}
    for day in all_days:
        months_back = (end.year - day.year) * 12 + end.month - day.month
        weights_by_day[day] = [sales_weight(p, day, end, months_back) for p in products]

    day_weights = [
        sum(weights_by_day[day]) * WEEKDAY_WEIGHT.get(day.weekday(), 1.0) for day in all_days
    ]
    order_days = rng.choices(all_days, weights=day_weights, k=count)

    drafts = []
    for day in order_days:
        weights = weights_by_day[day]
        size = rng.choices([1, 2, 3], weights=[70, 22, 8])[0]
        chosen: list[Product] = []
        while len(chosen) < size:
            product = rng.choices(products, weights=weights)[0]
            if product not in chosen:
                chosen.append(product)
        lines = tuple(OrderLine(p, rng.choices([1, 2, 3], weights=[80, 15, 5])[0]) for p in chosen)
        local = datetime.combine(day, time(rng.randint(8, 22), rng.randint(0, 59)), STORE_TZ)
        drafts.append((local.astimezone(UTC), lines))

    drafts.sort(key=lambda draft: draft[0])
    return [PlannedOrder(n, at, lines) for n, (at, lines) in enumerate(drafts, start=1)]
