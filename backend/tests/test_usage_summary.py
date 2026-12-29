"""The pure usage summaries (S-4.3, M-5.4), with numbers calculated by hand.

accepted % = approved / (approved + rejected) x 100, one decimal, ROUND_HALF_UP.
Pending decisions are not "decided": they are shown, never counted in the percent.
"""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.usage.summary import decision_summary, weekly_summary

ZONE = ZoneInfo("Asia/Jerusalem")  # UTC+2 in winter


def test_three_approved_one_rejected_one_pending_is_75_percent_of_decided():
    # 3 / (3 + 1) = 75.0%. Counting the pending one would give 3 / 5 = 60%: wrong.
    rows = [("reorder", "approved")] * 3 + [("reorder", "rejected"), ("reorder", "pending")]
    summary = decision_summary(rows)
    reorder = summary.types["reorder"]
    assert (reorder.approved, reorder.rejected, reorder.pending) == (3, 1, 1)
    assert reorder.accepted_percent == Decimal("75.0")
    assert str(reorder.accepted_percent) == "75.0"
    assert summary.total == reorder


def test_per_type_and_total():
    # profit: 1/(1+2) = 33.33.. -> 33.3; promote: 2/3 = 66.66.. -> 66.7;
    # dead_stock: only pending -> no percent (None, not 0); reorder: nothing.
    # total: approved 3, rejected 3, pending 2 -> 50.0
    rows = [
        ("profit", "approved"),
        ("profit", "rejected"),
        ("profit", "rejected"),
        ("promote", "approved"),
        ("promote", "approved"),
        ("promote", "rejected"),
        ("dead_stock", "pending"),
        ("dead_stock", "pending"),
    ]
    summary = decision_summary(rows)
    assert list(summary.types) == ["reorder", "profit", "dead_stock", "promote"]
    assert summary.types["profit"].accepted_percent == Decimal("33.3")
    assert summary.types["promote"].accepted_percent == Decimal("66.7")
    assert summary.types["dead_stock"].accepted_percent is None
    assert summary.types["reorder"].accepted_percent is None
    total = summary.total
    assert (total.approved, total.rejected, total.pending) == (3, 3, 2)
    assert total.accepted_percent == Decimal("50.0")


def test_half_is_rounded_up():
    # 1 / 16 = 6.25% -> 6.3 (ROUND_HALF_UP; Python's default would give 6.2)
    rows = [("profit", "approved")] + [("profit", "rejected")] * 15
    assert decision_summary(rows).total.accepted_percent == Decimal("6.3")


def test_all_rejected_is_zero_not_none():
    assert decision_summary([("profit", "rejected")]).total.accepted_percent == Decimal("0.0")


def at(day, hour, minute=0):
    return datetime(*day, hour, minute, tzinfo=UTC)


def test_weeks_are_iso_weeks_of_the_stores_timezone():
    alice, bob = uuid4(), uuid4()
    events = [
        # Sunday 27-12 23:00 UTC = Monday 28-12 01:00 in the store -> 2026-W53
        ("decision_approved", alice, at((2026, 12, 27), 23)),
        ("decision_approved", alice, at((2026, 12, 29), 10)),  # same owner: counted once
        ("decision_approved", bob, at((2026, 12, 30), 10)),
        ("decision_rejected", bob, at((2027, 1, 3), 21)),  # Sunday 23:00 local: still W53
        # Sunday 03-01 22:30 UTC = Monday 04-01 00:30 local -> 2027-W01
        ("decision_rejected", alice, at((2027, 1, 3), 22, 30)),
        # Not approvals or rejections: they never make a week or an "owner who approved".
        ("screen_opened", alice, at((2027, 1, 12), 10)),
        ("action_undone", alice, at((2027, 1, 12), 10)),
        ("action_owner_done", bob, at((2027, 1, 12), 10)),
    ]
    weeks = weekly_summary(events, ZONE)
    assert [
        (w.week, w.starts_on.isoformat(), w.owners_approved, w.approved, w.rejected) for w in weeks
    ] == [  # newest first
        ("2027-W01", "2027-01-04", 0, 0, 1),
        ("2026-W53", "2026-12-28", 2, 3, 1),
    ]


def test_a_deleted_account_keeps_its_click_but_is_not_an_owner():
    [week] = weekly_summary([("decision_approved", None, at((2026, 12, 29), 10))], ZONE)
    assert (week.owners_approved, week.approved) == (0, 1)


def test_no_events_no_weeks():
    assert weekly_summary([], ZONE) == []
