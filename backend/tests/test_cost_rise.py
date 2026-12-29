"""Supplier price rise (S-6.2): type "profit", reason "cost_rise".

Hand numbers (VAT 18%): a variant sold at 59.00 incl. VAT (50.00 without).
  40 -> 44: (44 - 40) / 40 = 10.0% -> decision; profit per unit 50.00 - 44 = 6.00
  40 -> 41: 2.5% -> none
  40 -> 42: exactly 5.0% -> decision (the threshold is "at least 5%")
  first cost ever (no earlier one) -> none: nothing to compare with
  a change 30 days old -> decision; 31 days -> none
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url
from app.llm.explain import explain
from app.llm.fake import DraftLLM
from app.profit.decisions import (
    CostChange,
    ProfitDecision,
    allowed_numbers,
    cost_rise_decisions,
    explanation_prompt,
    strongest_only,
)
from app.profit.decisions_job import refresh_profit_decisions

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
VAT = Decimal("0.18")


def change(old="40", new="44", price="59.00", age=10, product=None) -> CostChange:
    return CostChange(
        product_id=product or uuid4(),
        variant_id=uuid4(),
        price=None if price is None else Decimal(price),
        old_cost=None if old is None else Decimal(old),
        new_cost=None if new is None else Decimal(new),
        changed_at=NOW - timedelta(days=age),
    )


def numbers(decision):
    return {n.name: (n.value, n.unit) for n in decision.numbers}


def test_40_to_44_is_a_10_percent_rise_and_a_decision():
    [found] = cost_rise_decisions([change()], VAT, NOW)
    assert found.reason == "cost_rise"
    assert numbers(found) == {
        "old_cost": ("40.00", "ILS"),
        "new_cost": ("44.00", "ILS"),
        "rise_percent": ("10.0", "percent"),
        "current_price": ("59.00", "ILS"),
        "profit_per_unit": ("6.00", "ILS"),
    }


def test_40_to_41_is_2_and_a_half_percent_so_no_decision():
    assert cost_rise_decisions([change(new="41")], VAT, NOW) == []


def test_exactly_5_percent_is_enough_and_just_under_is_not():
    [found] = cost_rise_decisions([change(new="42")], VAT, NOW)
    assert numbers(found)["rise_percent"] == ("5.0", "percent")
    # 41.99 is 4.975%: it would show as "5.0" but the exact number is under 5.
    assert cost_rise_decisions([change(new="41.99")], VAT, NOW) == []


def test_no_previous_cost_no_decision():
    assert cost_rise_decisions([change(old=None)], VAT, NOW) == []
    assert cost_rise_decisions([change(old="0")], VAT, NOW) == []  # no percent of zero


def test_no_current_price_or_cost_no_decision():
    assert cost_rise_decisions([change(price=None)], VAT, NOW) == []
    assert cost_rise_decisions([change(price="0")], VAT, NOW) == []
    assert cost_rise_decisions([change(new=None)], VAT, NOW) == []


def test_a_change_older_than_30_days_is_old_news():
    assert len(cost_rise_decisions([change(age=30)], VAT, NOW)) == 1
    assert cost_rise_decisions([change(age=31)], VAT, NOW) == []


def test_one_card_per_product_for_the_biggest_rise():
    product = uuid4()
    small = change(new="44", product=product)  # 10%
    big = change(new="50", product=product)  # 25%
    [found] = cost_rise_decisions([small, big], VAT, NOW)
    assert numbers(found)["new_cost"] == ("50.00", "ILS")
    assert numbers(found)["profit_per_unit"] == ("0.00", "ILS")


def test_stop_selling_does_not_remove_the_cost_rise_card():
    [rise] = cost_rise_decisions([change()], VAT, NOW)
    stop = ProfitDecision(rise.product_id, "stop_selling", (), "high")
    assert strongest_only([rise], [stop]) == [rise, stop]


@pytest.mark.anyio
@pytest.mark.parametrize(("new", "word"), [("44", "רווח של 6.00"), ("55", "הפסד של 5.00")])
async def test_the_draft_llm_writes_the_cost_rise_sentence_with_the_values_only(new, word):
    [found] = cost_rise_decisions([change(new=new)], VAT, NOW)
    text = await explain(DraftLLM(), explanation_prompt(found), allowed_numbers(found))
    assert "40.00" in text and "59.00" in text and word in text


# ---- the job, on a real database ----------------------------------------------------


def add_product(conn, store, name, old, new, age=10):
    """A product at 59.00 with cost history: `old` until `age` days ago, then `new`.
    old None: `new` is the first cost ever (valid_from NULL)."""
    product = conn.execute(
        "INSERT INTO core.products (store_id, platform_id, title, status)"
        " VALUES (%s, %s, %s, 'ACTIVE') RETURNING id",
        (store, f"p-{name}", name),
    ).fetchone()[0]
    variant = conn.execute(
        "INSERT INTO core.variants (store_id, product_id, platform_id, title, price,"
        " tracked) VALUES (%s, %s, %s, 'Default Title', 59.00, true) RETURNING id",
        (store, product, f"v-{name}"),
    ).fetchone()[0]
    changed = NOW - timedelta(days=age)
    rows = [(new, None, None)] if old is None else [(old, None, changed), (new, changed, None)]
    for cost, valid_from, valid_to in rows:
        conn.execute(
            "INSERT INTO core.variant_costs (store_id, variant_id, cost, source, valid_from,"
            " valid_to) VALUES (%s, %s, %s, 'manual', %s, %s)",
            (store, variant, cost, valid_from, valid_to),
        )
    return product


def rise_rows(test_db, store):
    with psycopg.connect(test_db.admin) as conn:
        return {
            row[0]: {n["name"]: n["value"] for n in row[1]}
            for row in conn.execute(
                "SELECT product_id, numbers FROM core.decisions"
                " WHERE store_id = %s AND reason = 'cost_rise' AND status = 'pending'",
                (store,),
            )
        }


@pytest.mark.anyio
async def test_the_job_saves_the_rise_and_only_for_its_own_store(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        bag = add_product(conn, two_stores.store_a, "bag", "40", "44")
        add_product(conn, two_stores.store_a, "mug", "40", "41")
        add_product(conn, two_stores.store_a, "pen", None, "44")
        add_product(conn, two_stores.store_a, "hat", "40", "44", age=45)
        add_product(conn, two_stores.store_b, "bag-b", "40", "44")
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    try:
        await refresh_profit_decisions(two_stores.store_a, engine, DraftLLM(), NOW)
        rows = rise_rows(test_db, two_stores.store_a)
        assert set(rows) == {bag}
        assert rows[bag]["rise_percent"] == "10.0"
        assert rows[bag]["profit_per_unit"] == "6.00"
        assert rise_rows(test_db, two_stores.store_b) == {}  # store B's job has not run

        # 31 days after the change the pending card no longer holds: removed.
        later = NOW + timedelta(days=21)
        await refresh_profit_decisions(two_stores.store_a, engine, DraftLLM(), later)
        assert rise_rows(test_db, two_stores.store_a) == {}
    finally:
        await engine.dispose()
