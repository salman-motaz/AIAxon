"""Email alerts for urgent cases (S-3.5): one email per event, to the FAKE outbox.

Urgent = a pending reorder decision whose days_of_cover is below its
supplier_lead_time (the stock runs out before a delivery could arrive). Nothing
here sends a real email: OutboxEmail writes to core.email_outbox.
"""

import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.alerts import urgent
from app.alerts.job import send_urgent_alerts
from app.alerts.urgent import compose_email, is_urgent
from app.config import get_settings
from app.db import sqlalchemy_url
from app.email.outbox import OutboxEmail, get_email_sender, masked
from app.llm.explain import InventedNumberError, PromiseWordsError
from app.worker import reorder_decisions_store
from tests.test_costs_api import clients  # noqa: F401  (a fixture used by name)
from tests.test_reorder_decisions_job import UMBRELLA_NOW, add, run
from tests.test_store_isolation import app_connection, ids

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
BASE = "http://localhost:5173"

# Stock 8, sells 2 a day -> 4.0 days left; the supplier needs 7 -> urgent.
# Order: 2 × (7 + 14) - 8 = 34.
URGENT = {
    "units_in_stock": "8",
    "daily_forecast": "2.00",
    "days_of_cover": "4.0",
    "supplier_lead_time": "7",
    "cover_target": "14",
    "order_quantity": "34",
}
# Stock 20 at 2 a day -> 10.0 days left, more than the 7 the supplier needs.
CALM = {**URGENT, "units_in_stock": "20", "days_of_cover": "10.0", "order_quantity": "22"}


# ---- the rule and the text (pure) ----------------------------------------------


@pytest.mark.parametrize(
    ("cover", "lead", "expected"),
    [("4.0", "7", True), ("6.9", "7", True), ("7.0", "7", False), ("10.0", "7", False)],
)
def test_urgent_means_it_runs_out_before_the_delivery(cover, lead, expected):
    assert is_urgent({"days_of_cover": cover, "supplier_lead_time": lead}) is expected


def test_a_decision_without_the_numbers_is_not_urgent():
    assert is_urgent({"order_quantity": "5"}) is False


def test_the_email_is_hebrew_with_the_decision_numbers_and_a_link():
    subject, body = compose_email("מטריה", "Default Title", URGENT, f"{BASE}/?tab=decisions")
    assert "מטריה" in subject and "עומד להיגמר" in subject
    for value in ("8", "4.0", "7", "34"):
        assert value in body
    assert "Default Title" not in subject + body  # Shopify's name for "no variants"
    assert body.rstrip().endswith(f"{BASE}/?tab=decisions")


def test_digits_in_the_product_and_variant_title_are_allowed():
    subject, body = compose_email("מטען 20W", "2 מטר", URGENT, f"{BASE}/?tab=decisions")
    assert "מטען 20W" in subject and "2 מטר" in body


def test_an_empty_shelf_is_said_to_be_empty_not_about_to_run_out():
    numbers = {**URGENT, "units_in_stock": "0", "days_of_cover": "0.0", "order_quantity": "42"}
    subject, body = compose_email("מטריה", None, numbers, f"{BASE}/x")
    assert "אזל" in subject and "אזל" in body and "עומד להיגמר" not in subject + body


def test_a_title_cannot_add_lines_to_the_subject():
    subject, _ = compose_email("Umbrella\r\nBcc: x@example.com", None, URGENT, f"{BASE}/x")
    assert "\n" not in subject and "\r" not in subject


def test_a_template_bug_with_an_extra_number_is_refused(monkeypatch):
    monkeypatch.setattr(urgent, "BODY", urgent.BODY + "\nנותרו 999 שניות")
    with pytest.raises(InventedNumberError):
        compose_email("מטריה", None, URGENT, f"{BASE}/x")


# ---- the sender ------------------------------------------------------------------


def test_addresses_are_masked():
    assert masked("alice@example.com") == "a***@example.com"
    assert masked("not-an-address") == "n***"


def test_outbox_is_the_default_and_anything_else_is_refused():
    assert get_settings().email_provider == "outbox"
    sender = get_email_sender(SimpleNamespace(email_provider="outbox"), uuid4(), None)
    assert isinstance(sender, OutboxEmail)
    with pytest.raises(ValueError):
        get_email_sender(SimpleNamespace(email_provider="smtp"), uuid4(), None)


# ---- the job ---------------------------------------------------------------------


@pytest.fixture
async def shop(test_db, two_stores):
    two_stores.engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    yield two_stores
    await two_stores.engine.dispose()


def decision(test_db, store, title="מטריה", numbers=URGENT, status="pending"):
    """A product, a variant and a reorder decision, inserted as the owner."""
    with psycopg.connect(test_db.admin) as conn:
        product = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, %s, %s, 'ACTIVE') RETURNING id",
            (store, f"p-{uuid4()}", title),
        ).fetchone()[0]
        variant = conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price, tracked)"
            " VALUES (%s, %s, %s, 'Default Title', 50, true) RETURNING id",
            (store, product, f"v-{uuid4()}"),
        ).fetchone()[0]
        items = [{"name": n, "value": v, "unit": "units"} for n, v in numbers.items()]
        decided_at = None if status == "pending" else NOW
        conn.execute(
            "INSERT INTO core.decisions (store_id, type, product_id, variant_id, reason,"
            " numbers, confidence, status, decided_at)"
            " VALUES (%s, 'reorder', %s, %s, 'reorder', %s, 'high', %s, %s)",
            (store, product, variant, json.dumps(items), status, decided_at),
        )
    return product, variant


async def alert(shop, store=None, sender=None):
    store = store or shop.store_a
    sender = sender or OutboxEmail(store, shop.engine)
    return await send_urgent_alerts(store, shop.engine, sender, NOW)


def outbox(test_db):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT store_id, to_address, subject, body FROM core.email_outbox"
            " ORDER BY created_at, subject, to_address"
        ).fetchall()


def events(test_db):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(
            "SELECT store_id, kind, variant_id, created_at FROM core.alert_events"
        ).fetchall()


@pytest.mark.anyio
async def test_two_runs_send_one_email(shop, test_db, caplog):
    _, variant = decision(test_db, shop.store_a)
    caplog.set_level(logging.INFO)
    assert (await alert(shop))["events"] == 1
    assert (await alert(shop))["events"] == 0
    ((store, to, subject, body),) = outbox(test_db)
    assert (store, to) == (shop.store_a, "alice@example.com")
    assert "מטריה" in subject and "34" in body
    assert f"/?tab=decisions&store={shop.store_a}" in body
    assert events(test_db) == [(shop.store_a, "run_out", variant, NOW)]
    assert "email queued to a***@example.com" in caplog.text
    assert "alice@example.com" not in caplog.text


@pytest.mark.anyio
async def test_a_second_urgent_variant_gets_a_second_email(shop, test_db):
    decision(test_db, shop.store_a)
    await alert(shop)
    decision(test_db, shop.store_a, title="מטען")
    assert (await alert(shop))["events"] == 1
    assert [row[2].count("מטען") for row in outbox(test_db)].count(1) == 1
    assert len(outbox(test_db)) == 2 and len(events(test_db)) == 2


@pytest.mark.anyio
async def test_every_member_gets_one_email_for_the_one_event(shop, test_db):
    with psycopg.connect(test_db.admin) as conn:
        dana = conn.execute(
            "INSERT INTO core.accounts (email) VALUES ('dana@example.com') RETURNING id"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO core.store_members (store_id, account_id) VALUES (%s, %s)",
            (shop.store_a, dana),
        )
    decision(test_db, shop.store_a)
    counts = await alert(shop)
    await alert(shop)
    assert counts == {"events": 1, "emails": 2}
    assert [row[1] for row in outbox(test_db)] == ["alice@example.com", "dana@example.com"]
    assert len(events(test_db)) == 1


@pytest.mark.anyio
async def test_store_b_member_never_gets_store_a_email(shop, test_db):
    decision(test_db, shop.store_a, title="מטריה")
    decision(test_db, shop.store_b, title="תיק")
    await alert(shop, shop.store_a)
    assert [(r[0], r[1]) for r in outbox(test_db)] == [(shop.store_a, "alice@example.com")]
    assert "תיק" not in outbox(test_db)[0][3]
    await alert(shop, shop.store_b)
    by_address = {r[1]: r[2] for r in outbox(test_db)}
    assert "מטריה" in by_address["alice@example.com"] and "תיק" in by_address["bob@example.com"]


@pytest.mark.anyio
async def test_alerts_switched_off_send_nothing_until_switched_on(shop, test_db):
    decision(test_db, shop.store_a)
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.store_settings (store_id, alerts_enabled) VALUES (%s, false)",
            (shop.store_a,),
        )
    assert await alert(shop) == {"events": 0, "emails": 0}
    assert outbox(test_db) == [] and events(test_db) == []
    with psycopg.connect(test_db.admin) as conn:
        conn.execute("UPDATE core.store_settings SET alerts_enabled = true")
    assert (await alert(shop))["events"] == 1


@pytest.mark.anyio
async def test_only_pending_urgent_reorders_alert(shop, test_db):
    decision(test_db, shop.store_a, numbers=CALM)
    decision(test_db, shop.store_a, status="approved")
    decision(test_db, shop.store_a, status="rejected")
    assert await alert(shop) == {"events": 0, "emails": 0}
    assert outbox(test_db) == []


@pytest.mark.anyio
async def test_a_refused_text_is_not_sent_and_is_tried_again_later(shop, test_db, monkeypatch):
    decision(test_db, shop.store_a)
    with monkeypatch.context() as broken:
        broken.setattr(urgent, "BODY", urgent.BODY + " 999")
        assert await alert(shop) == {"events": 0, "emails": 0}
    assert outbox(test_db) == [] and events(test_db) == []
    assert (await alert(shop))["events"] == 1


class BrokenSender:
    async def send(self, to, subject, body):
        raise RuntimeError(f"cannot reach the server for {to}")


@pytest.mark.anyio
async def test_when_no_email_goes_out_the_next_run_tries_again(shop, test_db, caplog):
    decision(test_db, shop.store_a)
    assert await alert(shop, sender=BrokenSender()) == {"events": 0, "emails": 0}
    assert events(test_db) == []
    assert "alice@example.com" not in caplog.text
    assert (await alert(shop))["events"] == 1


@pytest.mark.anyio
async def test_a_real_reorder_decision_is_alerted(shop, test_db):
    # Umbrella all year, 5-6 a day, stock 0, lead 7 -> order 116, cover 0.0 -> urgent.
    add(test_db, shop.store_a, "Umbrella", "all_year")
    await run(shop, now=UMBRELLA_NOW)
    assert (await alert(shop))["events"] == 1
    ((_, _, subject, body),) = outbox(test_db)
    assert "Umbrella" in subject and "116" in body


@pytest.mark.anyio
async def test_the_worker_sends_the_alerts_after_the_reorder_decisions(monkeypatch):
    calls = []

    async def fake_refresh(store_id, engine, llm, now):
        calls.append(("refresh", str(store_id), now))
        return {"created": 1}

    async def fake_alerts(store_id, engine, sender, now):
        calls.append(("alerts", str(store_id), now))
        assert isinstance(sender, OutboxEmail) and sender.store_id == store_id
        return {"events": 1, "emails": 1}

    monkeypatch.setattr("app.worker.refresh_reorder_decisions", fake_refresh)
    monkeypatch.setattr("app.worker.send_urgent_alerts", fake_alerts)
    monkeypatch.setattr("app.worker.get_engine", lambda: None)
    store = str(uuid4())
    counts = await reorder_decisions_store({}, store)
    assert counts == {"created": 1, "alerts": {"events": 1, "emails": 1}}
    assert [c[0] for c in calls] == ["refresh", "alerts"]
    assert calls[0][1:] == calls[1][1:]


# ---- the list on the website ------------------------------------------------------


@pytest.mark.anyio
async def test_members_see_their_store_alerts(shop, test_db, clients):  # noqa: F811
    decision(test_db, shop.store_a, title="מטריה")
    decision(test_db, shop.store_b, title="תיק")
    await alert(shop, shop.store_a)
    await alert(shop, shop.store_b)
    alice = clients(shop.alice)
    (row,) = alice.get(f"/stores/{shop.store_a}/alerts").json()
    assert row["kind"] == "run_out" and row["product_title"] == "מטריה"
    assert row["variant_title"] == "Default Title"
    assert datetime.fromisoformat(row["created_at"]) == NOW
    assert set(row) == {"kind", "product_title", "variant_title", "created_at"}
    assert alice.get(f"/stores/{shop.store_b}/alerts").status_code == 404


# ---- Row-Level Security ------------------------------------------------------------


@pytest.mark.anyio
async def test_store_a_cannot_read_or_write_store_b_alerts(shop, test_db):
    product, variant = decision(test_db, shop.store_b)
    await alert(shop, shop.store_b)
    with app_connection(test_db, store_id=shop.store_a) as conn:
        assert ids(conn, "SELECT store_id FROM core.alert_events") == set()
        assert ids(conn, "SELECT store_id FROM core.email_outbox") == set()
    with app_connection(test_db, store_id=shop.store_b) as conn:
        assert ids(conn, "SELECT store_id FROM core.alert_events") == {shop.store_b}
        assert ids(conn, "SELECT store_id FROM core.email_outbox") == {shop.store_b}
    for insert, values in (
        (
            "INSERT INTO core.email_outbox (store_id, to_address, subject, body)"
            " VALUES (%s, 'x@example.com', 's', 'b')",
            (shop.store_b,),
        ),
        (
            "INSERT INTO core.alert_events (store_id, kind, product_id, variant_id,"
            " decision_id) VALUES (%s, 'run_out', %s, %s, %s)",
            (shop.store_b, product, variant, uuid4()),
        ),
    ):
        with app_connection(test_db, store_id=shop.store_a) as conn:
            with pytest.raises(InsufficientPrivilege, match="row-level security"):
                conn.execute(insert, values)
            conn.rollback()


# ---- promise words (final review I-3) --------------------------------------------


def test_a_promise_word_in_the_title_does_not_stop_an_urgent_email():
    # The title is the owner's own text: the alert must still go out (controller's call).
    subject, body = compose_email("Guaranteed dry umbrella", None, URGENT, f"{BASE}/x")
    assert "Guaranteed dry umbrella" in subject


def test_a_promise_word_in_the_template_is_refused(monkeypatch):
    from app.alerts import urgent

    monkeypatch.setattr(urgent, "BODY", urgent.BODY + "\nמובטח שיימכר.")
    with pytest.raises(PromiseWordsError) as refused:
        compose_email("מטריה", None, URGENT, f"{BASE}/x")
    assert refused.value.words == ["מובטח"]


@pytest.mark.anyio
async def test_an_alert_for_a_title_with_a_promise_word_is_sent(shop, test_db):
    decision(test_db, shop.store_a, title="מטריה מובטחת")
    assert (await alert(shop))["events"] == 1
    assert len(outbox(test_db)) >= 1
