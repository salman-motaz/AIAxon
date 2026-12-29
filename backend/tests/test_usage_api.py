"""Usage events and the owner-review numbers (S-4.3, M-5.4): routes, isolation, atomicity.

Real database (aiaxon_test). The client is Alice, member of store A (Shopify) and of
the demo store D (FAKE platform).
"""

import asyncio
from uuid import uuid4

import psycopg
import pytest
from psycopg.errors import CheckViolation, InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url, store_session
from app.usage.record import record_screen_opened
from scripts.usage_report import report
from tests.test_actions_api import approve, demo_discount, post
from tests.test_actions_api import client as client  # noqa: F401  (fixture)
from tests.test_actions_executor import add_decision
from tests.test_actions_executor import stores as stores  # noqa: F401  (fixture)
from tests.test_store_isolation import app_connection


def events(test_db, store=None):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT kind, account_id, decision_id, decision_type FROM core.usage_events"
            " WHERE CAST(%s AS uuid) IS NULL OR store_id = %s ORDER BY at, id",
            (store, store),
        ).fetchall()


def reject(client, store, decision):
    return client.post(f"/stores/{store}/decisions/{decision}/reject")


def reorder(test_db, store, status="pending"):
    return add_decision(test_db, store, "reorder", None, status=status)


def decision_status(test_db, decision):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT status FROM core.decisions WHERE id = %s", (decision,)
        ).fetchone()[0]


def action_status(test_db, action):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute("SELECT status FROM core.actions WHERE id = %s", (action,)).fetchone()[
            0
        ]


# --- recording ---


def test_approve_and_reject_record_one_event_each(client, test_db, stores):
    first, second = reorder(test_db, stores.demo), reorder(test_db, stores.demo)
    approve(client, stores.demo, first)
    reject(client, stores.demo, second)
    assert events(test_db) == [
        ("decision_approved", stores.alice, first, "reorder"),
        ("decision_rejected", stores.alice, second, "reorder"),
    ]


def test_a_refused_second_click_records_nothing(client, test_db, stores):
    decision = reorder(test_db, stores.demo)
    approve(client, stores.demo, decision)
    assert approve(client, stores.demo, decision).status_code == 409
    assert reject(client, stores.demo, decision).status_code == 409
    assert reject(client, stores.demo, uuid4()).status_code == 404
    assert len(events(test_db)) == 1


def test_i_did_it_and_undo_are_recorded_once(client, test_db, stores):
    ordered = reorder(test_db, stores.demo)
    ask = approve(client, stores.demo, ordered).json()["action"]
    assert post(client, stores.demo, ask["id"], "done").status_code == 200
    assert post(client, stores.demo, ask["id"], "done").status_code == 409

    discount, _ = demo_discount(test_db, stores)
    change = approve(client, stores.demo, discount).json()["action"]
    assert post(client, stores.demo, change["id"], "undo").status_code == 200
    assert post(client, stores.demo, change["id"], "undo").status_code == 409

    assert [(e[0], e[2], e[3]) for e in events(test_db)] == [
        ("decision_approved", ordered, "reorder"),
        ("action_owner_done", ordered, "reorder"),
        ("decision_approved", discount, "dead_stock"),
        ("action_undone", discount, "dead_stock"),
    ]


def test_a_refused_undo_records_nothing(client, test_db, stores):
    decision, variants = demo_discount(test_db, stores)
    action = approve(client, stores.demo, decision).json()["action"]
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.variants SET price = 90 WHERE id = %s", (variants[0],))
    assert post(client, stores.demo, action["id"], "undo").status_code == 409
    assert [e[0] for e in events(test_db)] == ["decision_approved"]


class Boom(Exception):
    pass


async def boom(*args, **kwargs):
    raise Boom


def test_event_and_approval_are_one_transaction(client, test_db, stores, monkeypatch):
    """If the event cannot be written the approval is rolled back too, and nothing runs."""
    decision, _ = demo_discount(test_db, stores)
    monkeypatch.setattr("app.decisions.routes.record_decision_click", boom)
    with pytest.raises(Boom):
        approve(client, stores.demo, decision)
    assert decision_status(test_db, decision) == "pending"
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT count(*) FROM core.actions").fetchone() == (0,)


def test_event_and_owner_done_are_one_transaction(client, test_db, stores, monkeypatch):
    ask = approve(client, stores.demo, reorder(test_db, stores.demo)).json()["action"]
    monkeypatch.setattr("app.actions.executor.record_action_event", boom)
    with pytest.raises(Boom):
        post(client, stores.demo, ask["id"], "done")
    assert action_status(test_db, ask["id"]) == "waiting_owner"
    assert [e[0] for e in events(test_db)] == ["decision_approved"]


# --- screen opened ---


def open_screen(client, store, screen="decisions"):
    return client.post(f"/stores/{store}/usage/screen", json={"screen": screen})


def test_screen_opened_at_most_once_per_account_per_store_per_hour(client, test_db, stores):
    assert open_screen(client, stores.demo).json() == {"recorded": True}
    assert open_screen(client, stores.demo).json() == {"recorded": False}
    assert open_screen(client, stores.store_a).json() == {"recorded": True}  # another store
    assert len(events(test_db, stores.demo)) == 1
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.usage_events SET at = now() - interval '61 minutes'")
    assert open_screen(client, stores.demo).json() == {"recorded": True}
    assert len(events(test_db, stores.demo)) == 2


def test_screen_opened_at_the_same_moment_records_once(test_db, stores):
    async def run():
        engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)

        async def once():
            async with store_session(stores.demo, engine) as conn:
                return await record_screen_opened(conn, stores.demo, stores.alice)

        try:
            return await asyncio.gather(*[once() for _ in range(5)])
        finally:
            await engine.dispose()

    assert sorted(asyncio.run(run())) == [False] * 4 + [True]


def test_only_the_decisions_screen_and_only_my_store(client, test_db, stores):
    assert open_screen(client, stores.demo, "stats").status_code == 422
    assert open_screen(client, stores.store_b).status_code == 404
    assert client.get(f"/stores/{stores.store_b}/usage/weekly").status_code == 404
    assert client.get(f"/stores/{stores.store_b}/usage/decisions").status_code == 404
    assert events(test_db) == []


# --- the numbers ---


def seed_five(client, test_db, store):
    """Reorder: 3 approved, 1 rejected, 1 pending -> accepted 75.0% of decided."""
    decisions = [reorder(test_db, store) for _ in range(5)]
    for decision in decisions[:3]:
        approve(client, store, decision)
    reject(client, store, decisions[3])


def test_decisions_summary_and_its_cross_check_with_the_events(client, test_db, stores):
    seed_five(client, test_db, stores.demo)

    body = client.get(f"/stores/{stores.demo}/usage/decisions").json()

    reorder_row = {
        "type": "reorder",
        "approved": 3,
        "rejected": 1,
        "pending": 1,
        "accepted_percent": "75.0",
    }
    assert body["demo"] is True
    assert body["types"][0] == reorder_row
    assert [t["type"] for t in body["types"]] == ["reorder", "profit", "dead_stock", "promote"]
    assert body["types"][1]["accepted_percent"] is None
    assert body["total"] == {k: v for k, v in reorder_row.items() if k != "type"}
    # Cross-check: the events, counted on their own, say the same as core.decisions.
    with psycopg.connect(test_db.admin) as conn:
        counted = dict(
            conn.execute(
                "SELECT kind, count(*) FROM core.usage_events WHERE store_id = %s"
                " AND decision_type = 'reorder' GROUP BY kind",
                (stores.demo,),
            ).fetchall()
        )
    assert counted == {"decision_approved": 3, "decision_rejected": 1}
    [week] = client.get(f"/stores/{stores.demo}/usage/weekly").json()["weeks"]
    assert (week["owners_approved"], week["approved"], week["rejected"]) == (1, 3, 1)


def test_empty_store(client, test_db, stores):
    body = client.get(f"/stores/{stores.store_a}/usage/decisions").json()
    assert body["demo"] is False
    assert body["total"] == {"approved": 0, "rejected": 0, "pending": 0, "accepted_percent": None}
    weekly = client.get(f"/stores/{stores.store_a}/usage/weekly").json()
    assert weekly == {"timezone": "Asia/Jerusalem", "weeks": []}


def test_usage_report_counts_only(client, test_db, stores):
    seed_five(client, test_db, stores.demo)
    reorder(test_db, stores.store_b)

    text = "\n".join(report(test_db.admin))

    assert "@" not in text  # never an email address
    assert str(stores.alice) not in text
    blocks = text.split("\n\n")

    def total_of(store):
        block = next(b for b in blocks if str(store) in b)
        return next(line for line in block.splitlines() if line.split()[0] == "total").split()

    # total  approved 3  rejected 1  pending 1  accepted 75.0%
    assert total_of(stores.demo) == "total approved 3 rejected 1 pending 1 accepted 75.0%".split()
    assert total_of(stores.store_b) == "total approved 0 rejected 0 pending 1 accepted -".split()


# --- the table: isolation, no free text, append-only ---


def insert_event(conn, store, kind="screen_opened", decision_type=None):
    conn.execute(
        "INSERT INTO core.usage_events (store_id, kind, decision_type) VALUES (%s, %s, %s)",
        (store, kind, decision_type),
    )


def test_store_a_cannot_read_or_write_store_b_events(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        insert_event(conn, two_stores.store_a)
        insert_event(conn, two_stores.store_b)
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        rows = conn.execute("SELECT store_id FROM core.usage_events").fetchall()
        assert rows == [(two_stores.store_a,)]
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            insert_event(conn, two_stores.store_b)
        conn.rollback()


def test_events_hold_ids_and_codes_only(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        columns = dict(
            conn.execute(
                "SELECT column_name, data_type FROM information_schema.columns"
                " WHERE table_schema = 'core' AND table_name = 'usage_events'"
            ).fetchall()
        )
    assert columns == {
        "id": "bigint",
        "store_id": "uuid",
        "account_id": "uuid",
        "kind": "text",
        "decision_id": "uuid",
        "decision_type": "text",
        "at": "timestamp with time zone",
    }
    # The two text columns take only fixed codes: nothing typed by anyone fits in.
    for kind, decision_type in (("hello Dana", None), ("screen_opened", "hello Dana")):
        with psycopg.connect(test_db.admin) as conn, pytest.raises(CheckViolation):
            insert_event(conn, two_stores.store_a, kind, decision_type)


@pytest.mark.parametrize(
    "statement", ["UPDATE core.usage_events SET at = now()", "DELETE FROM core.usage_events"]
)
def test_the_api_cannot_rewrite_events(test_db, two_stores, statement):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        with pytest.raises(InsufficientPrivilege):
            conn.execute(statement)
        conn.rollback()
