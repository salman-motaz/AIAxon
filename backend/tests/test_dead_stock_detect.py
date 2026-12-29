"""Dead stock detection (M-3.1): in stock, and no sale for `dead_days` days.

Pure code, no database. Hand numbers from docs/prototype/plans/phase-3.md, Task 3.3.
A product that was never sold counts from the day we first saw it, so a product
added last week is new, not dead.
"""

from datetime import date, timedelta

import pytest
from app.deadstock.detect import DeadStockInput, days_without_sale, is_dead

TODAY = date(2026, 12, 29)


def item(stock=3, last_sale_days_ago=None, first_seen_days_ago=200, dead_days=60):
    return DeadStockInput(
        product_id="p1",
        stock=stock,
        last_sale_day=None
        if last_sale_days_ago is None
        else TODAY - timedelta(days=last_sale_days_ago),
        first_seen_day=TODAY - timedelta(days=first_seen_days_ago),
        today=TODAY,
        dead_days=dead_days,
    )


def test_last_sale_61_days_ago_with_stock_is_dead():
    i = item(stock=3, last_sale_days_ago=61)
    assert days_without_sale(i) == 61
    assert is_dead(i) is True


def test_last_sale_59_days_ago_is_not_dead():
    i = item(stock=3, last_sale_days_ago=59)
    assert days_without_sale(i) == 59
    assert is_dead(i) is False


def test_exactly_dead_days_without_a_sale_is_dead():
    # 60 full days with no sale = "no sale in the last 60 days".
    assert is_dead(item(last_sale_days_ago=60)) is True


def test_no_stock_is_never_dead_stock():
    # Nothing on the shelf: nothing to clear, whatever the sales.
    assert is_dead(item(stock=0, last_sale_days_ago=61)) is False
    assert is_dead(item(stock=-2, last_sale_days_ago=61)) is False


def test_never_sold_and_first_seen_70_days_ago_is_dead():
    i = item(last_sale_days_ago=None, first_seen_days_ago=70)
    assert days_without_sale(i) == 70
    assert is_dead(i) is True


def test_never_sold_but_first_seen_10_days_ago_is_a_new_product_not_dead():
    i = item(last_sale_days_ago=None, first_seen_days_ago=10)
    assert days_without_sale(i) == 10
    assert is_dead(i) is False


def test_dead_days_must_be_positive():
    with pytest.raises(ValueError):
        is_dead(item(dead_days=0))
