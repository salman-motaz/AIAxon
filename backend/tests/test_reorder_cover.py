"""Days of cover and the reorder plan without a season (S-3.2), hand numbers from
docs/prototype/plans/phase-3.md Task 3.2.

  reorder point = L + 7 (REVIEW_DAYS);  order = ceil(rate × (L + C) − stock)
"""

from datetime import date
from decimal import Decimal

from app.reorder.cover import days_of_cover
from app.reorder.plan import REVIEW_DAYS, ReorderInput, blocked_reason, reorder_plan

D = Decimal
TODAY = date(2027, 5, 10)


def _input(**kw) -> ReorderInput:
    base = dict(
        stock=14,
        daily_rate=D("3.5"),
        lead_time_days=7,
        cover_target_days=14,
        season=None,
        today=TODAY,
        trend="flat",
        recent_rate=None,
        season_end=None,
        in_season=True,
        season_confirmed=True,
    )
    base.update(kw)
    return ReorderInput(**base)


def test_cover_is_stock_over_rate():
    # 14 / 3.5 = 4
    assert days_of_cover(14, D("3.5")) == D("4")


def test_cover_negative_stock():
    # oversold: −5 / 4 = −1.25 (already short)
    assert days_of_cover(-5, D("4")) == D("-1.25")


def test_cover_unknown_without_rate():
    assert days_of_cover(14, D("0")) is None
    assert days_of_cover(14, D("-1")) is None


def test_review_days_is_seven():
    assert REVIEW_DAYS == 7


def test_plan_without_season():
    # cover 14 / 3.5 = 4 < 7 + 7 = 14 -> order ceil(3.5 × 21 − 14) = ceil(59.5) = 60
    p = reorder_plan(_input())
    assert p is not None
    assert p.order_quantity == 60
    assert p.days_of_cover == D("4")
    assert p.capped is False and p.cap_reason is None
    assert p.season_end is None
    assert p.daily_rate_used == D("3.5")


def test_no_plan_when_cover_is_high():
    # 100 / 3.5 = 28.57 >= 14
    i = _input(stock=100)
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "enough_cover"


def test_no_plan_at_exactly_the_reorder_point():
    # 49 / 3.5 = 14 = reorder point -> not below it
    assert reorder_plan(_input(stock=49)) is None


def test_no_plan_without_rate():
    i = _input(daily_rate=D("0"))
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "no_rate"


def test_all_year_season_is_not_capped():
    # same numbers as the first plan -> 60, not capped
    p = reorder_plan(_input(season="all_year", season_end=date(2027, 5, 12), in_season=False))
    assert p is not None
    assert p.order_quantity == 60
    assert p.capped is False


def test_blocked_reason_none_when_there_is_a_plan():
    assert blocked_reason(_input()) is None
