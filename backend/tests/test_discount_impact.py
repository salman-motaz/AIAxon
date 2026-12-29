"""The real impact of a past discount (M-6.1), the pure part: "estimate, not a promise".

  baseline per day = mean units on the USABLE days of the 28 days before the discount
  expected         = baseline per day × usable days during the discount
  impact           = actual units on those usable days − expected

A usable day: the store was open and the product could be bought (mart.daily_sales
marks, S-2.1). The day the discount was made is half before and half after, so it is in
neither window (Claude's call); the window during ends the day before the undo, or
yesterday. Fewer than 14 usable days during, or no usable day before -> unknown: never a
number made of stock-outs ("out of stock" would read as "the discount lost sales").

No database, network or clock. Every number calculated by hand.
"""

import json
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.actions.impact import MIN_DAYS_DURING, SalesDay, discount_impact
from app.db import get_engine, sqlalchemy_url
from app.main import app
from app.stats.routes import get_now
from tests.test_actions_executor import DISCOUNT, add_decision, add_product
from tests.test_actions_executor import stores as stores  # noqa: F401  (fixture)
from tests.test_stats_api import NOW

DONE = date(2026, 11, 1)  # the discount was made on Nov 1 (store-local)


def days(first: date, values) -> dict[date, SalesDay]:
    """One entry per day from `first`: an int = units on a usable day, "out" = out of stock
    (0 units, not usable), ("out", n) = n units sold on a day marked out of stock."""
    out = {}
    for n, value in enumerate(values):
        day = first + timedelta(days=n)
        if value == "out":
            out[day] = SalesDay(0, False)
        elif isinstance(value, tuple):
            out[day] = SalesDay(value[1], False)
        else:
            out[day] = SalesDay(value, True)
    return out


BEFORE = DONE - timedelta(days=28)  # Oct 4: the first of the 28 days before
DURING = DONE + timedelta(days=1)  # Nov 2: the first full day of the discount


def test_the_plan_numbers_baseline_2_a_day_14_days_actual_40_is_plus_12():
    # Before: Oct 4 .. Oct 31, 28 usable days × 2 units = 56 -> 56 / 28 = 2 a day.
    # During: Nov 2 .. Nov 15, 14 usable days: 12 × 3 + 2 × 2 = 40 units.
    # Expected 2 × 14 = 28 -> impact 40 − 28 = +12 units.
    history = days(BEFORE, [2] * 28) | days(DURING, [3] * 12 + [2] * 2)
    impact = discount_impact(history, DONE, date(2026, 11, 15))

    assert impact.known
    assert impact.reason is None
    assert impact.usable_days_before == 28
    assert impact.usable_days_during == 14
    assert impact.baseline_per_day == D("2.00")
    assert impact.expected_units == D("28.0")
    assert impact.actual_units == 40
    assert impact.impact == D("12.0")


def test_out_of_stock_on_every_day_during_is_unknown_not_negative():
    # 14 days during, all out of stock (0 units): no usable day -> unknown, never −28.
    history = days(BEFORE, [2] * 28) | days(DURING, ["out"] * 14)
    impact = discount_impact(history, DONE, date(2026, 11, 15))

    assert not impact.known
    assert impact.reason == "few_usable_days"
    assert impact.usable_days_during == 0
    assert impact.impact is None and impact.expected_units is None


def test_no_usable_day_before_is_unknown():
    history = days(BEFORE, ["out"] * 28) | days(DURING, [3] * 14)
    impact = discount_impact(history, DONE, date(2026, 11, 15))
    assert (impact.known, impact.reason, impact.usable_days_before) == (False, "no_baseline", 0)
    assert impact.baseline_per_day is None


def test_no_sales_rows_before_is_unknown_too():
    # A product added on the day of the discount: no history to compare with.
    impact = discount_impact(days(DURING, [3] * 14), DONE, date(2026, 11, 15))
    assert (impact.known, impact.reason) == (False, "no_baseline")


def test_a_discount_that_ran_under_14_days_is_unknown():
    # Nov 2 .. Nov 14: 13 days.
    history = days(BEFORE, [2] * 28) | days(DURING, [3] * 13)
    impact = discount_impact(history, DONE, date(2026, 11, 14))
    assert MIN_DAYS_DURING == 14
    assert (impact.known, impact.reason, impact.usable_days_during) == (False, "too_short", 13)


def test_14_days_with_some_out_of_stock_is_unknown():
    # 14 days, 2 of them out of stock: 12 usable < 14.
    history = days(BEFORE, [2] * 28) | days(DURING, [3] * 12 + ["out"] * 2)
    impact = discount_impact(history, DONE, date(2026, 11, 15))
    assert (impact.known, impact.reason, impact.usable_days_during) == (
        False,
        "few_usable_days",
        12,
    )


def test_only_usable_days_count_on_both_sides():
    # Before: 14 usable days × 3 = 42 and 14 out-of-stock days (0): 42 / 14 = 3 a day
    #   (not 42 / 28 = 1.5: an empty shelf is not "no demand").
    # During: Nov 2 .. Nov 21 = 20 days; 16 usable with 50 units (14 × 3 + 2 × 4),
    #   and 4 days marked out of stock, one of them with 5 units sold: not counted.
    # Expected 3 × 16 = 48 -> impact 50 − 48 = +2.
    before = days(BEFORE, [3, "out"] * 14)
    during = days(DURING, [3] * 14 + [4] * 2 + ["out"] * 3 + [("out", 5)])
    impact = discount_impact(before | during, DONE, date(2026, 11, 21))
    assert (impact.usable_days_before, impact.usable_days_during) == (14, 16)
    assert impact.baseline_per_day == D("3.00")
    assert (impact.expected_units, impact.actual_units, impact.impact) == (D("48.0"), 50, D("2.0"))


def test_a_missing_day_counts_as_not_usable():
    # Nov 2 .. Nov 16 = 15 days, but Nov 9 has no row (no data): 14 usable days.
    during = days(DURING, [2] * 15)
    del during[date(2026, 11, 9)]
    impact = discount_impact(days(BEFORE, [2] * 28) | during, DONE, date(2026, 11, 16))
    assert impact.usable_days_during == 14
    assert (impact.expected_units, impact.actual_units, impact.impact) == (D("28.0"), 28, D("0.0"))


def test_a_discount_that_sold_less_is_negative():
    # Baseline 2 a day × 14 = 28; actual 14 × 1 = 14 -> −14.
    history = days(BEFORE, [2] * 28) | days(DURING, [1] * 14)
    impact = discount_impact(history, DONE, date(2026, 11, 15))
    assert impact.impact == D("-14.0")


def test_a_fractional_baseline_is_rounded_only_for_showing():
    # Before: 28 usable days, 50 units (22 × 2 + 6 × 1) -> 50 / 28 = 1.785714... a day.
    # During: 15 days × 2 = 30 units. Expected 50 / 28 × 15 = 26.7857... -> 26.8;
    # impact 30 − 26.7857... = 3.2142... -> 3.2 (computed on the exact numbers).
    history = days(BEFORE, [2] * 22 + [1] * 6) | days(DURING, [2] * 15)
    impact = discount_impact(history, DONE, date(2026, 11, 16))
    assert impact.baseline_per_day == D("1.79")
    assert (impact.expected_units, impact.impact) == (D("26.8"), D("3.2"))


def test_the_day_of_the_discount_and_days_outside_the_windows_are_ignored():
    # 100 units on Nov 1 (the day it was made), on Oct 3 (29 days before) and on Nov 16
    # (after the last day): none of them count.
    history = (
        days(BEFORE, [2] * 28)
        | days(DURING, [3] * 12 + [2] * 2)
        | {DONE: SalesDay(100, True), date(2026, 10, 3): SalesDay(100, True)}
        | {date(2026, 11, 16): SalesDay(100, True)}
    )
    impact = discount_impact(history, DONE, date(2026, 11, 15))
    assert impact.impact == D("12.0")


def test_a_last_day_before_the_first_day_is_too_short():
    impact = discount_impact(days(BEFORE, [2] * 28), DONE, DONE)
    assert (impact.known, impact.reason, impact.usable_days_during) == (False, "too_short", 0)


# ---- on the Actions screen: GET /stores/{id}/actions (real database, RLS on) --------

# The clock is NOW (2026-12-16 10:00 UTC, 12:00 in Jerusalem): yesterday = Dec 15.
#
# Discount 1 ("done"), made 2026-12-01 10:00 UTC (Dec 1 in Jerusalem) on two variants:
#   before  Nov 3 .. Nov 30 (28 days): each variant 1 a day -> 2 a day for the product
#   during  Dec 2 .. Dec 15 (14 days): variant 1 2 a day (28), variant 2 1 a day on 12 days
#           and 0 on 2 days (12) -> 40 units
#   expected 2 × 14 = 28 -> impact 40 − 28 = +12 units (the plan's numbers).
# Discount 2 ("undone" on Dec 16), made Nov 30: its product was out of stock every day
#   during (Dec 1 .. Dec 15) -> unknown, never "−30".
# An ask-the-owner action and a failed discount: no impact (null).


@pytest.fixture
def impact_client(test_db, stores, log_in):
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as test_client:
        log_in(test_client, stores.alice)
        yield test_client
    app.dependency_overrides.clear()


def sales_rows(conn, store, product, variant, first, units, status="in_stock"):
    """One mart.daily_sales row per day from `first`, `units` a list of units sold."""
    for n, sold_units in enumerate(units):
        conn.execute(
            "INSERT INTO mart.daily_sales (store_id, variant_id, product_id, day, units_sold,"
            " orders, net_sales, units_returned, returns_value, stock_status, store_closed)"
            " VALUES (%s, %s, %s, %s, %s, %s, 0, 0, 0, %s, false)",
            (store, variant, product, first + timedelta(days=n), sold_units, sold_units, status),
        )


def made_discount(conn, store, decision, variants, status, done_at, undone_at=None, error=None):
    planned = {"variants": [{"variant_id": str(v), "platform_id": "x"} for v in variants]}
    return conn.execute(
        "INSERT INTO core.actions (store_id, decision_id, kind, status, planned, before, after,"
        " done_at, undone_at, error)"
        " VALUES (%s, %s, 'discount', %s, %s, '{\"variants\": []}', '{\"variants\": []}',"
        " %s, %s, %s) RETURNING id",
        (store, decision, status, json.dumps(planned), done_at, undone_at, error),
    ).fetchone()[0]


@pytest.fixture
def impact_data(test_db, stores):
    d = stores.demo
    umbrella, (v1, v2) = add_product(
        test_db, d, "מטריה", [("i-1", "84.00", "117.00"), ("i-2", "84.00", "117.00")]
    )
    coat, (coat_v,) = add_product(test_db, d, "מעיל", [("i-3", "84.00", "117.00")])
    first = add_decision(test_db, d, "dead_stock", "discount", umbrella, DISCOUNT)
    second = add_decision(test_db, d, "dead_stock", "discount", coat, DISCOUNT)
    third = add_decision(test_db, d, "dead_stock", "discount", coat, DISCOUNT)
    asked = add_decision(test_db, d, "profit", "loss", coat, [])
    with psycopg.connect(test_db.admin) as conn:
        sales_rows(conn, d, umbrella, v1, date(2026, 11, 3), [1] * 28 + [5] + [2] * 14)
        sales_rows(conn, d, umbrella, v2, date(2026, 11, 3), [1] * 28 + [5] + [1] * 12 + [0] * 2)
        sales_rows(conn, d, coat, coat_v, date(2026, 11, 2), [1] * 28)
        sales_rows(conn, d, coat, coat_v, date(2026, 11, 30), [0] * 16, status="out_of_stock")
        ids = SimpleNamespace(
            done=made_discount(conn, d, first, [v1, v2], "done", NOW - timedelta(days=15)),
            undone=made_discount(
                conn, d, second, [coat_v], "undone", NOW - timedelta(days=16), NOW
            ),
            failed=made_discount(conn, d, third, [coat_v], "failed", None, error="write_failed"),
            asked=conn.execute(
                "INSERT INTO core.actions (store_id, decision_id, kind, status)"
                " VALUES (%s, %s, 'ask_owner', 'waiting_owner') RETURNING id",
                (d, asked),
            ).fetchone()[0],
        )
    return ids


def test_the_actions_screen_gets_the_real_impact_of_a_discount(impact_client, stores, impact_data):
    response = impact_client.get(f"/stores/{stores.demo}/actions")
    assert response.status_code == 200, response.text
    by_id = {a["id"]: a for a in response.json()}

    assert by_id[str(impact_data.done)]["impact"] == {
        "known": True,
        "reason": None,
        "first_day": "2026-12-02",
        "last_day": "2026-12-15",
        "usable_days_before": 28,
        "usable_days_during": 14,
        "baseline_per_day": "2.00",
        "expected_units": "28.0",
        "actual_units": 40,
        "impact": "12.0",
    }
    coat = by_id[str(impact_data.undone)]["impact"]
    # Undone on Dec 16: counted until Dec 15. Out of stock every day: unknown.
    assert (coat["known"], coat["reason"], coat["impact"]) == (False, "few_usable_days", None)
    assert (coat["first_day"], coat["last_day"]) == ("2026-12-01", "2026-12-15")
    assert by_id[str(impact_data.failed)]["impact"] is None
    assert by_id[str(impact_data.asked)]["impact"] is None


def test_another_store_sees_no_impact_of_the_demo_store(impact_client, stores, impact_data):
    # Alice is a member of store A too: its log has none of the demo store's actions.
    body = impact_client.get(f"/stores/{stores.store_a}/actions").json()
    assert body == []
