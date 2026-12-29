"""Anti-goal tests for reorder decisions (intent §10, "a decision an experienced shop
owner would immediately see as stupid"). Numbers from docs/prototype/plans/phase-3.md
Task 3.2, calculated by hand.

Which §10 anti-goal each test covers:
- test_no_umbrellas_at_end_of_winter:
    "Order 120 winter umbrellas" when winter is about to end.
- test_few_umbrellas_with_12_days_left:
    the same, with winter ending inside the order's horizon (smaller order).
- test_no_200_summer_shirts_at_end_of_summer:
    "Order 200 more summer shirts" when summer is about to end.
- test_no_umbrellas_out_of_season:
    the same family: never order a seasonal product out of its season.
- test_guard_inputs_cannot_be_left_out:
    the same family: a caller can't switch the season / falling guards off by omission.
"""

from datetime import date
from decimal import ROUND_CEILING, Decimal

import pytest

from app.reorder.plan import ReorderInput, blocked_reason, reorder_plan

D = Decimal


def _unguarded(rate: Decimal, stock: int, horizon: int) -> int:
    return int((rate * horizon - stock).to_integral_value(rounding=ROUND_CEILING))


def test_no_umbrellas_at_end_of_winter():
    # today 03-25, winter ends 03-31, stock 0, rate 5.72 (120 / 21), L 7, C 14
    # arrival 04-01 is after the season -> no order. Unguarded: ceil(5.72 × 21) = ceil(120.12) = 121
    i = ReorderInput(
        stock=0,
        daily_rate=D("5.72"),
        lead_time_days=7,
        cover_target_days=14,
        season="winter",
        today=date(2027, 3, 25),
        trend="flat",
        recent_rate=None,
        season_end=date(2027, 3, 31),
        in_season=True,
        season_confirmed=True,
    )
    assert _unguarded(D("5.72"), 0, 21) == 121
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "season_over_before_delivery"


def test_few_umbrellas_with_12_days_left():
    # today 03-20, stock 10, rate 4 -> arrival 03-27; 03-27..03-31 = 5 days;
    # stock at arrival max(0, 10 − 28) = 0 -> ceil(4 × 5) = 20. Unguarded ceil(84 − 10) = 74
    i = ReorderInput(
        stock=10,
        daily_rate=D("4"),
        lead_time_days=7,
        cover_target_days=14,
        season="winter",
        today=date(2027, 3, 20),
        trend="flat",
        recent_rate=None,
        season_end=date(2027, 3, 31),
        in_season=True,
        season_confirmed=True,
    )
    assert _unguarded(D("4"), 10, 21) == 74
    p = reorder_plan(i)
    assert p is not None
    assert p.order_quantity == 20
    assert p.capped is True and p.cap_reason == "season_ending"


def test_no_200_summer_shirts_at_end_of_summer():
    # today 09-20, summer ends 09-30, stock 0, rate 9.52 (200 / 21) -> arrival 09-27;
    # 09-27..09-30 = 4 days -> ceil(9.52 × 4) = ceil(38.08) = 39 < 200
    i = ReorderInput(
        stock=0,
        daily_rate=D("9.52"),
        lead_time_days=7,
        cover_target_days=14,
        season="summer",
        today=date(2027, 9, 20),
        trend="flat",
        recent_rate=None,
        season_end=date(2027, 9, 30),
        in_season=True,
        season_confirmed=True,
    )
    assert _unguarded(D("9.52"), 0, 21) == 200
    p = reorder_plan(i)
    assert p is not None
    assert p.order_quantity == 39
    assert p.order_quantity < 200
    assert p.capped is True and p.cap_reason == "season_ending"


def test_guard_inputs_cannot_be_left_out():
    # I-1: without season_end / in_season / recent_rate the guards would silently be off
    # (121 umbrellas at the end of winter), so they are required fields.
    with pytest.raises(TypeError):
        ReorderInput(  # type: ignore[call-arg]
            stock=0,
            daily_rate=D("5.72"),
            lead_time_days=7,
            cover_target_days=14,
            season="winter",
            today=date(2027, 3, 25),
            trend="flat",
        )


def test_no_umbrellas_out_of_season():
    # mid-summer: winter product, not in season -> nothing, whatever the forecast says
    i = ReorderInput(
        stock=0,
        daily_rate=D("5.72"),
        lead_time_days=7,
        cover_target_days=14,
        season="winter",
        today=date(2027, 7, 1),
        trend="flat",
        recent_rate=None,
        season_end=None,
        in_season=False,
        season_confirmed=True,
    )
    assert reorder_plan(i) is None
    assert blocked_reason(i) == "out_of_season"


def test_season_confirmed_is_required_too():
    # Phase-3 review C-1: forgetting it would silently switch the short-cover cap off.
    with pytest.raises(TypeError):
        ReorderInput(  # type: ignore[call-arg]
            stock=0,
            daily_rate=D("5.52"),
            lead_time_days=7,
            cover_target_days=14,
            season=None,
            today=date(2027, 3, 20),
            trend="flat",
            recent_rate=None,
            season_end=None,
            in_season=True,
        )


def test_rain_boots_without_a_confirmed_season_get_only_a_short_cover():
    """Phase-3 review C-1: "Rain boots", no confirmed tag, 2027-03-20, rate 5.52, stock 0,
    lead 7: not L + C = 21 days (ceil(115.92) = 116) but L + REVIEW_DAYS = 14 days:
    ceil(5.52 × 14) = ceil(77.28) = 78, capped 'season_unconfirmed'."""
    base = dict(
        stock=0,
        daily_rate=D("5.52"),
        lead_time_days=7,
        cover_target_days=14,
        season=None,
        today=date(2027, 3, 20),
        trend="flat",
        recent_rate=None,
        season_end=None,
        in_season=True,
    )
    plan = reorder_plan(ReorderInput(**base, season_confirmed=False))
    assert (plan.order_quantity, plan.capped, plan.cap_reason) == (78, True, "season_unconfirmed")
    confirmed = reorder_plan(ReorderInput(**base, season_confirmed=True))
    assert (confirmed.order_quantity, confirmed.capped) == (116, False)


def test_a_season_cap_smaller_than_the_short_cover_keeps_its_reason():
    # Suggested winter (unconfirmed), 2027-03-20, stock 10, rate 4: season cap 20 < short
    # cover ceil(4 × 14 − 10) = 46 -> 20, 'season_ending' (the stronger, smaller one).
    plan = reorder_plan(
        ReorderInput(
            stock=10,
            daily_rate=D("4"),
            lead_time_days=7,
            cover_target_days=14,
            season="winter",
            today=date(2027, 3, 20),
            trend="flat",
            recent_rate=None,
            season_end=date(2027, 3, 31),
            in_season=True,
            season_confirmed=False,
        )
    )
    assert (plan.order_quantity, plan.cap_reason) == (20, "season_ending")
