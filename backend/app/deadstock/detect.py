"""Which products are dead stock (M-3.1): in stock, and no sale for `dead_days` days.

Anti-goal it guards (intent §6 type 3, §10 "a decision an experienced shop owner would
immediately see as stupid"): calling a product dead when it was only added last week,
or when there is nothing left on the shelf. A product that was never sold counts from
the day we first saw it, so a new product gets `dead_days` days before it can be dead.

Pure code: no database, network or clock. `today` is passed in, like everywhere else
(intent §14 rule 3). `dead_days` is the store setting `dead_stock_days` (default 60).
"""

from dataclasses import dataclass
from datetime import date
from typing import Any


@dataclass(frozen=True)
class DeadStockInput:
    product_id: Any
    stock: int  # units on hand now (all variants of the product)
    last_sale_day: date | None  # None: never sold
    first_seen_day: date  # the first day we knew the product
    today: date
    dead_days: int


def days_without_sale(i: DeadStockInput) -> int:
    """Days since the last sale; for a product never sold, days since we first saw it."""
    since = i.last_sale_day if i.last_sale_day is not None else i.first_seen_day
    return (i.today - since).days


def is_dead(i: DeadStockInput) -> bool:
    """In stock, no sale in the last `dead_days` days, and known for at least that long.

    "No sale in the last 60 days" means 60 or more full days since the last sale:
    last sale 60 days ago -> dead, 59 days ago -> not.
    """
    if i.dead_days <= 0:
        raise ValueError("dead_days must be positive")
    if i.stock <= 0:
        return False  # nothing on the shelf: nothing to clear
    known_long_enough = (i.today - i.first_seen_day).days >= i.dead_days
    return known_long_enough and days_without_sale(i) >= i.dead_days
