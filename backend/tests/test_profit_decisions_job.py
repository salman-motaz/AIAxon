"""The profit decisions job (M-2.3): "sold at a loss" / "thin margin" decisions in
core.decisions, with an explanation that has only the code's numbers.

Real database (aiaxon_test), the job runs as the API's role, so Row-Level Security
is on. Rows are inserted with the owner connection. Both stores are in
Asia/Jerusalem and sell in ILS. The clock is NOW (2026-12-16 10:00 UTC), so the
30-day period is 2026-11-16 .. 2026-12-15. Every number was calculated by hand.
"""

import logging
from datetime import UTC, timedelta

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url
from app.jobs import FORECAST, PROFIT_DECISIONS
from app.llm.base import LLMError
from app.llm.fake import DraftLLM, FakeLLM
from app.profit.decisions_job import refresh_profit_decisions
from app.worker import (
    WorkerSettings,
    profit_decisions_all_stores,
    profit_decisions_store,
    sync_store_history,
)
from tests.test_forecast_job import FakeRedis
from tests.test_profit_api import CostRows
from tests.test_stats_api import NOW

LAMP_LOSS = [
    {"name": "units_sold", "value": "2", "unit": "units"},
    {"name": "revenue", "value": "167.80", "unit": "ILS"},
    {"name": "total_cost", "value": "180.00", "unit": "ILS"},
    {"name": "profit", "value": "-12.20", "unit": "ILS"},
    {"name": "margin", "value": "-7.3", "unit": "percent"},
    {"name": "period_days", "value": "30", "unit": "days"},
]
MUG_THIN = [
    {"name": "units_sold", "value": "2", "unit": "units"},
    {"name": "revenue", "value": "100.00", "unit": "ILS"},
    {"name": "total_cost", "value": "92.00", "unit": "ILS"},
    {"name": "profit", "value": "8.00", "unit": "ILS"},
    {"name": "margin", "value": "8.0", "unit": "percent"},
    {"name": "thin_margin", "value": "10", "unit": "percent"},
    {"name": "period_days", "value": "30", "unit": "days"},
]


@pytest.fixture
async def shop(test_db, two_stores):
    """Store A: a loss, a thin margin, an ok product, one without a cost and a deleted
    one at a loss. Store B: a product at a loss and one pending decision of its own."""
    with psycopg.connect(test_db.admin) as conn:
        a = CostRows(conn, two_stores.store_a)

        lamp = a.product("Lamp")
        lamp_v = a.variant(lamp)
        a.cost(lamp_v, "90", "manual")
        # 2 × 99.00 = 198.00, tax 30.20 -> 167.80; cost 2 × 90 = 180 -> −12.20 (−7.27% -> −7.3)
        a.line(a.order("2026-12-10 10:00"), lamp_v, 2, "99.00", "0", "30.20")

        mug = a.product("Mug")
        mug_v = a.variant(mug)
        a.cost(mug_v, "46", "csv")
        # 2 × 59.00 = 118.00, tax 18.00 -> 100.00; cost 92 -> 8.00 (8.0%, under 10%)
        a.line(a.order("2026-12-11 10:00"), mug_v, 2, "59.00", "0", "18.00")

        shirt = a.product("Shirt")
        shirt_v = a.variant(shirt)
        a.cost(shirt_v, "80", "store")
        # 117.00, tax 17.85 -> 99.15; cost 80 -> 19.15 (19.3%): ok
        a.line(a.order("2026-12-12 10:00"), shirt_v, 1, "117.00", "0", "17.85")

        cap_v = a.variant(a.product("Cap"))  # no cost: no decision, never a guess
        a.line(a.order("2026-12-13 10:00"), cap_v, 1, "23.60", "0", "3.60")

        gone_v = a.variant(a.product("Gone", deleted=True))
        a.cost(gone_v, "60", "manual")
        # 50.00 − 60 = −10.00, but the product was deleted from the store
        a.line(a.order("2026-12-13 11:00"), gone_v, 1, "59.00", "0", "9.00")

        b = CostRows(conn, two_stores.store_b)
        b_product = b.product("B secret")
        b_v = b.variant(b_product)
        b.cost(b_v, "200", "store")
        b.line(b.order("2026-12-14 10:00"), b_v, 1, "118.00", "0", "18.00")  # 100 − 200: loss
    two_stores.lamp, two_stores.mug, two_stores.shirt = lamp, mug, shirt
    two_stores.b_product = b_product
    two_stores.lamp_v, two_stores.mug_v = lamp_v, mug_v
    two_stores.b_pending = add_decision(test_db, two_stores.store_b, None, None, type_="reorder")
    two_stores.engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield two_stores
    await two_stores.engine.dispose()


def add_decision(test_db, store_id, product_id, reason, status="pending", days_ago=0, **kw):
    """Insert a decision as the owner. A decided one gets decided_at = NOW − days_ago."""
    decided_at = None if status == "pending" else NOW - timedelta(days=days_ago)
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, reason, numbers,"
            " confidence, status, created_at, decided_at)"
            " VALUES (%s, %s, %s, %s, '[]', 'low', %s, %s, %s) RETURNING id",
            (
                store_id,
                kw.get("type_", "profit"),
                product_id,
                reason,
                status,
                NOW - timedelta(days=days_ago + 1),
                decided_at,
            ),
        ).fetchone()[0]


def decisions(test_db, store_id):
    """{(product_id, reason, status): row} of one store, read as the owner."""
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute(
            "SELECT id, product_id, reason, status, numbers, confidence, explanation,"
            " created_at FROM core.decisions WHERE store_id = %s AND type = 'profit'",
            (store_id,),
        ).fetchall()
    return {(r[1], r[2], r[3]): r for r in rows}


async def run(shop, llm=None, now=NOW, store=None):
    return await refresh_profit_decisions(
        store or shop.store_a, shop.engine, llm or DraftLLM(), now
    )


def set_cost(test_db, variant_id, cost):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.variant_costs SET cost = %s WHERE variant_id = %s", (cost, variant_id)
        )


# ---- what is created --------------------------------------------------------------


@pytest.mark.anyio
async def test_loss_and_thin_margin_decisions_are_created_with_their_numbers(shop, test_db):
    counts = await run(shop)

    assert counts == {
        "created": 2,
        "updated": 0,
        "removed": 0,
        "skipped_recent": 0,
        "no_explanation": 0,
    }
    saved = decisions(test_db, shop.store_a)
    # Only these two: Shirt is ok, Cap has no cost, Gone was deleted from the store.
    assert set(saved) == {(shop.lamp, "loss", "pending"), (shop.mug, "thin_margin", "pending")}

    lamp = saved[(shop.lamp, "loss", "pending")]
    assert lamp[4] == LAMP_LOSS
    assert lamp[5] == "medium"  # 2 units
    assert lamp[6] == (
        "בתקופה של 30 ימים נמכרו 2 יחידות של המוצר בהפסד של 12.20 ₪ (רווחיות -7.3%)."
        " כדאי לבדוק את המחיר או את עלות הרכישה. ההחלטה שלך."
    )
    mug = saved[(shop.mug, "thin_margin", "pending")]
    assert mug[4] == MUG_THIN
    assert "8.00 ₪" in mug[6] and "מתחת ל-10%" in mug[6]


@pytest.mark.anyio
async def test_the_title_never_reaches_the_llm(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.products SET title = 'Pack of 12' WHERE id = %s", (shop.lamp,))
    llm = FakeLLM("נמכרו 12 יחידות.")  # 12 from the title: not a number the code gave
    counts = await run(shop, llm=llm)
    assert not any("Pack of 12" in prompt for prompt in llm.prompts)
    assert counts["no_explanation"] == 2  # refused, the title's 12 is not allowed
    # With the draft LLM the explanation names no product; the card shows the title.
    await run(shop)
    explanation = decisions(test_db, shop.store_a)[(shop.lamp, "loss", "pending")][6]
    assert "Pack of 12" not in explanation and "12 " not in explanation.replace("12.20", "")


# ---- the LLM never shows an invented number (intent §10) -------------------------


@pytest.mark.anyio
async def test_an_invented_number_means_no_explanation_but_the_decision_is_saved(shop, test_db):
    # 12.30 is not a number the code gave (the loss is 12.20).
    llm = FakeLLM("המנורה נמכרה בהפסד של 12.30 ₪.")
    counts = await run(shop, llm=llm)

    assert counts["created"] == 2 and counts["no_explanation"] == 2
    saved = decisions(test_db, shop.store_a)
    lamp = saved[(shop.lamp, "loss", "pending")]
    assert lamp[6] is None  # never shown
    assert lamp[4] == LAMP_LOSS  # the owner still sees the numbers
    assert len(llm.prompts) == 2  # it was asked, and refused by the check


class BrokenLLM:
    async def complete(self, prompt):
        raise LLMError("quota")


class BuggyLLM:
    async def complete(self, prompt):
        raise KeyError("a bug in the provider")


@pytest.mark.anyio
@pytest.mark.parametrize("llm", [BrokenLLM(), BuggyLLM()])
async def test_a_failing_llm_means_no_explanation_but_the_decision_is_saved(shop, test_db, llm):
    counts = await run(shop, llm=llm)
    assert (counts["created"], counts["no_explanation"]) == (2, 2)
    assert all(row[6] is None for row in decisions(test_db, shop.store_a).values())


# ---- running again -------------------------------------------------------------


@pytest.mark.anyio
async def test_running_twice_refreshes_instead_of_duplicating(shop, test_db):
    await run(shop, llm=FakeLLM("no digits here"))
    first = decisions(test_db, shop.store_a)[(shop.lamp, "loss", "pending")]

    # A third lamp sold at the same price and cost: 3 units, 251.70, 270, −18.30 (−7.3%)
    with psycopg.connect(test_db.admin) as conn:
        a = CostRows(conn, shop.store_a)
        a.line(a.order("2026-12-14 10:00"), shop.lamp_v, 1, "99.00", "0", "15.10")
    counts = await run(shop)

    assert (counts["created"], counts["updated"], counts["removed"]) == (0, 2, 0)
    saved = decisions(test_db, shop.store_a)
    assert len(saved) == 2
    again = saved[(shop.lamp, "loss", "pending")]
    assert (again[0], again[7]) == (first[0], first[7])  # same id, same created_at
    assert [n["value"] for n in again[4]] == ["3", "251.70", "270.00", "-18.30", "-7.3", "30"]
    assert "18.30" in again[6]  # explanation refreshed with the new numbers


@pytest.mark.anyio
async def test_a_fixed_product_loses_its_pending_decision_but_decided_ones_stay(shop, test_db):
    await run(shop)
    # The owner approves the mug's decision, then fixes both costs.
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "UPDATE core.decisions SET status = 'approved', decided_at = %s WHERE product_id = %s",
            (NOW, shop.mug),
        )
    set_cost(test_db, shop.lamp_v, "50")  # 167.80 − 100 = 67.80: ok now
    set_cost(test_db, shop.mug_v, "30")  # 100 − 60 = 40.00: ok now

    counts = await run(shop)

    assert (counts["created"], counts["updated"], counts["removed"]) == (0, 0, 1)
    assert set(decisions(test_db, shop.store_a)) == {(shop.mug, "thin_margin", "approved")}


@pytest.mark.anyio
async def test_a_pending_decision_of_another_reason_is_replaced(shop, test_db):
    # The lamp's margin is now thin, not a loss: the loss decision goes, a thin one comes.
    await run(shop)
    set_cost(test_db, shop.lamp_v, "80")  # 167.80 − 160 = 7.80 (4.6%)
    counts = await run(shop)
    assert (counts["created"], counts["removed"]) == (1, 1)
    assert (shop.lamp, "thin_margin", "pending") in decisions(test_db, shop.store_a)
    assert (shop.lamp, "loss", "pending") not in decisions(test_db, shop.store_a)


# ---- not again for 30 days after the owner decided -------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("status", ["approved", "rejected"])
async def test_decided_29_days_ago_is_not_asked_again(shop, test_db, status):
    add_decision(test_db, shop.store_a, shop.lamp, "loss", status=status, days_ago=29)
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (1, 1)  # only the mug
    assert (shop.lamp, "loss", "pending") not in decisions(test_db, shop.store_a)


@pytest.mark.anyio
async def test_decided_31_days_ago_is_asked_again(shop, test_db):
    add_decision(test_db, shop.store_a, shop.lamp, "loss", "rejected", days_ago=31)
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (2, 0)
    assert (shop.lamp, "loss", "pending") in decisions(test_db, shop.store_a)


@pytest.mark.anyio
async def test_a_recent_decision_of_another_reason_does_not_block(shop, test_db):
    add_decision(test_db, shop.store_a, shop.lamp, "thin_margin", "rejected", days_ago=1)
    counts = await run(shop)
    assert (counts["created"], counts["skipped_recent"]) == (2, 0)


# ---- one store never touches another ---------------------------------------------


@pytest.mark.anyio
async def test_running_for_store_a_never_reads_or_writes_store_b(shop, test_db):
    b_other = add_decision(test_db, shop.store_b, None, None, type_="reorder")
    # A pending profit decision of B that A's run would call stale (A has no such
    # product and reason): A must never see it, so it must never delete it.
    b_profit = add_decision(test_db, shop.store_b, shop.b_product, "thin_margin")
    with psycopg.connect(test_db.admin) as conn:
        before = conn.execute(
            "SELECT id, status, numbers, explanation, confidence, created_at"
            " FROM core.decisions WHERE store_id = %s ORDER BY id",
            (shop.store_b,),
        ).fetchall()

    await run(shop)

    with psycopg.connect(test_db.admin) as conn:
        after = conn.execute(
            "SELECT id, status, numbers, explanation, confidence, created_at"
            " FROM core.decisions WHERE store_id = %s ORDER BY id",
            (shop.store_b,),
        ).fetchall()
        products_a = {
            r[0]
            for r in conn.execute(
                "SELECT product_id FROM core.decisions WHERE store_id = %s", (shop.store_a,)
            )
        }
    assert after == before and {r[0] for r in after} == {shop.b_pending, b_other, b_profit}
    # B's loss product was never read into A's profit: no decision for it in A.
    assert products_a == {shop.lamp, shop.mug}


@pytest.mark.anyio
async def test_store_b_gets_its_own_decision_and_store_a_keeps_its(shop, test_db):
    await run(shop)
    counts = await run(shop, store=shop.store_b)
    assert counts["created"] == 1 and counts["removed"] == 0
    assert len(decisions(test_db, shop.store_a)) == 2  # A's pending ones were not removed


# ---- how numbers are stored ------------------------------------------------------


@pytest.mark.anyio
async def test_numbers_are_stored_as_a_json_list_of_strings(shop, test_db):
    await run(shop)
    with psycopg.connect(test_db.admin) as conn:
        (kind,) = conn.execute(
            "SELECT DISTINCT jsonb_typeof(n -> 'value') FROM core.decisions,"
            " jsonb_array_elements(numbers) AS n WHERE store_id = %s",
            (shop.store_a,),
        ).fetchone()
    assert kind == "string"  # decimal strings, never JSON numbers (floats)


# ---- the worker ----------------------------------------------------------------


def test_the_job_is_registered_under_its_queue_name():
    assert profit_decisions_store.__name__ == PROFIT_DECISIONS
    assert profit_decisions_store in WorkerSettings.functions


def test_it_runs_every_night_at_2_45_utc_after_the_forecast():
    (nightly,) = [c for c in WorkerSettings.cron_jobs if c.coroutine is profit_decisions_all_stores]
    assert (nightly.hour, nightly.minute) == (2, 45)


@pytest.mark.anyio
async def test_the_nightly_job_queues_one_job_per_connected_store(fake_store, monkeypatch):
    monkeypatch.setattr("app.worker.get_engine", lambda: fake_store.engine)
    redis = FakeRedis()
    assert await profit_decisions_all_stores({"redis": redis}) == 1
    store = str(fake_store.store_id)
    assert redis.jobs == [(PROFIT_DECISIONS, store, f"{PROFIT_DECISIONS}:{store}")]


@pytest.mark.anyio
async def test_the_worker_job_runs_the_refresh_with_the_draft_llm(monkeypatch):
    calls = []

    async def fake_refresh(store_id, engine, llm, now):
        calls.append((str(store_id), type(llm), now.tzinfo))
        return {"created": 0}

    monkeypatch.setattr("app.worker.refresh_profit_decisions", fake_refresh)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    store = "11111111-1111-1111-1111-111111111111"
    assert await profit_decisions_store({}, store) == {"created": 0}
    assert calls == [(store, DraftLLM, UTC)]


@pytest.mark.anyio
async def test_the_first_sync_queues_the_forecast_and_the_profit_decisions(monkeypatch):
    store = "11111111-1111-1111-1111-111111111111"

    async def fake_platform_of(store_id):
        return object()

    async def fake_sync_history(*args, **kwargs):
        return {}

    async def fake_daily_sales(store_id, engine):
        return 0

    monkeypatch.setattr("app.worker.platform_of", fake_platform_of)
    monkeypatch.setattr("app.worker.get_cipher", lambda settings: None)
    monkeypatch.setattr("app.worker.webhook_url", lambda platform: None)
    monkeypatch.setattr("app.worker.sync_history", fake_sync_history)
    monkeypatch.setattr("app.worker.rebuild_daily_sales", fake_daily_sales)
    redis = FakeRedis()

    await sync_store_history({"redis": redis}, store)

    # Then the seasons, before the reorder decisions (tests/test_reorder_decisions_job.py).
    assert redis.jobs[:2] == [
        (FORECAST, store, f"{FORECAST}:{store}"),
        (PROFIT_DECISIONS, store, f"{PROFIT_DECISIONS}:{store}"),
    ]


@pytest.mark.anyio
async def test_a_promise_means_no_explanation_but_the_decision_is_saved(shop, test_db, caplog):
    """Final review I-3: no invented number, but "guaranteed" -> not shown (intent §10).
    Logged with the matched word only, never the text."""
    caplog.set_level(logging.WARNING)
    counts = await run(shop, llm=FakeLLM("Raise the price and profit is guaranteed."))
    assert (counts["created"], counts["no_explanation"]) == (2, 2)
    lamp = decisions(test_db, shop.store_a)[(shop.lamp, "loss", "pending")]
    assert lamp[6] is None and lamp[4] == LAMP_LOSS
    assert "promise words ['guarante']" in caplog.text
    assert "Raise the price" not in caplog.text
