"""The falling-trend and season guards (S-3.3), hand numbers.

Season inputs (season_end, in_season) would come from app/seasons/calendar.py; here
they are written directly so the test does not depend on the calendar.
"""

from datetime import date
from decimal import Decimal

import pytest

from app.reorder.plan import ReorderInput, blocked_reason, reorder_plan

D = Decimal


def _input(**kw) -> ReorderInput:
    base = dict(
        stock=10,
        daily_rate=D("4"),
        lead_time_days=7,
        cover_target_days=14,
        season=None,
        today=date(2027, 3, 20),
        trend="flat",
        recent_rate=None,
        season_end=None,
        in_season=True,
        season_confirmed=True,
    )
    base.update(kw)
    return ReorderInput(**base)


def test_falling_uses_recent_rate():
    # rate used 2 -> cover 10 / 2 = 5 < 14 -> order ceil(2 × 21 − 10) = 32
    p = reorder_plan(_input(trend="falling", recent_rate=D("2")))
    assert p is not None
    assert p.order_quantity == 32
    assert p.days_of_cover == D("5")
    assert p.daily_rate_used == D("2")
    assert p.capped is True and p.cap_reason == "falling"


def test_falling_without_recent_rate_is_not_capped():
    # ceil(4 × 21 − 10) = 74
    p = reorder_plan(_input(trend="falling", recent_rate=None))
    assert p is not None and p.order_quantity == 74 and p.capped is False


def test_recent_rate_ignored_when_not_falling():
    p = reorder_plan(_input(trend="flat", recent_rate=D("2")))
    assert p is not None and p.order_quantity == 74 and p.daily_rate_used == D("4")


def test_falling_recent_rate_not_lower_is_not_capped():
    p = reorder_plan(_input(trend="falling", recent_rate=D("5")))
    assert p is not None and p.order_quantity == 74 and p.capped is False


def test_falling_cover_can_stop_the_plan():
    # rate used 0.5 -> cover 10 / 0.5 = 20 >= 14 -> no plan
    i = _input(trend="falling", recent_rate=D("0.5"))
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "enough_cover"


def test_season_ending_caps():
    # arrival 03-27, days 03-27..03-31 = 5, stock at arrival max(0, 10 − 28) = 0
    # -> ceil(4 × 5) = 20 (unguarded 74)
    p = reorder_plan(_input(season="winter", season_end=date(2027, 3, 31)))
    assert p is not None
    assert p.order_quantity == 20
    assert p.capped is True and p.cap_reason == "season_ending"
    assert p.season_end == date(2027, 3, 31)


def test_season_ending_subtracts_stock_left_at_arrival():
    # stock 40, rate 4: cover 10 < 14; left at arrival 40 − 28 = 12
    # season ends 04-05: arrival 03-27, 10 days -> 40 − 12 = 28 (unguarded ceil(84 − 40) = 44)
    p = reorder_plan(_input(stock=40, season="winter", season_end=date(2027, 4, 5)))
    assert p is not None and p.order_quantity == 28 and p.cap_reason == "season_ending"


def test_season_far_away_is_not_capped():
    # season ends after today + 21 -> uncapped 74
    p = reorder_plan(_input(season="summer", season_end=date(2027, 9, 30)))
    assert p is not None and p.order_quantity == 74 and p.capped is False
    assert p.season_end == date(2027, 9, 30)


def test_out_of_season_no_order():
    i = _input(season="summer", season_end=None, in_season=False)
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "out_of_season"


def test_season_over_before_delivery():
    # arrival 03-27 after a season that ends 03-26
    i = _input(season="winter", season_end=date(2027, 3, 26))
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "season_over_before_delivery"


def test_arrival_on_last_season_day_orders_one_day():
    # season ends 03-27 = arrival -> 1 day × 4 = 4
    p = reorder_plan(_input(season="winter", season_end=date(2027, 3, 27)))
    assert p is not None and p.order_quantity == 4


def test_falling_and_season_ending_together():
    # falling first: rate used 2, cover 10 / 2 = 5 < 14
    # then season: 5 days × 2 = 10, stock at arrival max(0, 10 − 14) = 0 -> 10
    # reason: season_ending (the stronger)
    p = reorder_plan(
        _input(trend="falling", recent_rate=D("2"), season="winter", season_end=date(2027, 3, 31))
    )
    assert p is not None
    assert p.order_quantity == 10
    assert p.daily_rate_used == D("2")
    assert p.cap_reason == "season_ending" and p.capped is True


def test_season_cap_with_enough_stock_orders_nothing():
    # stock 50, rate 4: cover 12.5 < 14; left at arrival 50 − 28 = 22 >= 5 × 4 = 20 -> nothing
    i = _input(stock=50, season="winter", season_end=date(2027, 3, 31))
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "nothing_to_order"


def test_falling_recent_sales_stopped():
    # falling, recent rate 0 -> no plan, and the reason says the sales stopped
    i = _input(trend="falling", recent_rate=D("0"))
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "recent_sales_stopped"


def test_negative_stock_uncapped_adds_backorders():
    # stock −5 (oversold), rate 4, no season: cover −1.25 < 14 -> ceil(4 × 21 + 5) = 89
    p = reorder_plan(_input(stock=-5))
    assert p is not None and p.order_quantity == 89


def test_negative_stock_season_cap_keeps_backorders():
    # stock −5, rate 4, today 03-20, winter ends 03-31: arrival 03-27, 5 days × 4 = 20,
    # left at arrival max(0, −5 − 28) = 0, plus 5 backordered -> 25 (uncapped 89)
    p = reorder_plan(_input(stock=-5, season="winter", season_end=date(2027, 3, 31)))
    assert p is not None
    assert p.order_quantity == 25
    assert p.cap_reason == "season_ending"


@pytest.mark.parametrize(
    "kw",
    [
        {"lead_time_days": 0},
        {"lead_time_days": -3},
        {"cover_target_days": 0},
        {"daily_rate": D("-1")},
    ],
)
def test_invalid_input_raises(kw):
    with pytest.raises(ValueError):
        _input(**kw)


# ---- the store's own season (S-5.2) -------------------------------------------------
# The learned season no longer feeds this guard on its own: the two tests that were here
# pinned the old rule (Dec–Feb blocks a March order; Nov–Apr extends winter to 04-30).
# The controller's final ruling (I-1/I-2) lets a learned season only make an order
# smaller, through app/reorder/decisions.season_with_learned; its tests are in
# tests/test_reorder_decisions.py ("learned season" section).
