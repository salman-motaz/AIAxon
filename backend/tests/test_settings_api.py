"""Store settings (S-3.1): GET / PUT /stores/{store_id}/settings, and RLS on the table."""

from decimal import Decimal

import psycopg
import pytest
from app.settings.store_settings import StoreSettings, load_settings
from psycopg.errors import InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import sqlalchemy_url, store_session
from tests.test_costs_api import clients  # noqa: F401  (a fixture used by name)
from tests.test_store_isolation import app_connection, ids

DEFAULTS = {
    "default_lead_time_days": 7,
    "cover_target_days": 14,
    "min_margin_percent": "15",
    "dead_stock_days": 60,
    "max_discount_percent": "30",
    "alerts_enabled": True,
}


def url(store_id):
    return f"/stores/{store_id}/settings"


def test_a_store_without_a_row_has_the_defaults(clients, two_stores):  # noqa: F811
    assert clients(two_stores.alice).get(url(two_stores.store_a)).json() == DEFAULTS


def test_save_and_read_back(clients, two_stores, test_db):  # noqa: F811
    alice = clients(two_stores.alice)
    body = {
        "default_lead_time_days": 10,
        "cover_target_days": 21,
        "min_margin_percent": "12.50",
        "dead_stock_days": 90,
        "max_discount_percent": "40",
        "alerts_enabled": False,
    }
    saved = alice.put(url(two_stores.store_a), json=body)
    assert saved.status_code == 200
    assert saved.json() == {**body, "min_margin_percent": "12.5"}
    assert alice.get(url(two_stores.store_a)).json() == saved.json()
    # Saving again updates the one row.
    alice.put(url(two_stores.store_a), json=DEFAULTS)
    assert alice.get(url(two_stores.store_a)).json() == DEFAULTS
    with psycopg.connect(test_db.admin) as conn:
        rows = conn.execute("SELECT store_id, updated_by FROM core.store_settings").fetchall()
    assert rows == [(two_stores.store_a, two_stores.alice)]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("min_margin_percent", "95"),
        ("min_margin_percent", "-1"),
        ("min_margin_percent", "abc"),
        ("min_margin_percent", "1.234"),
        ("max_discount_percent", "0"),
        ("max_discount_percent", "91"),
        ("default_lead_time_days", 0),
        ("default_lead_time_days", 366),
        ("cover_target_days", 0),
        ("dead_stock_days", 4000),
    ],
)
def test_a_value_out_of_range_is_refused(clients, two_stores, test_db, field, value):  # noqa: F811
    response = clients(two_stores.alice).put(
        url(two_stores.store_a), json={**DEFAULTS, field: value}
    )
    assert response.status_code == 422
    assert response.json() == {"detail": f"invalid_{field}"}
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT count(*) FROM core.store_settings").fetchone() == (0,)


def test_a_float_percent_is_refused(clients, two_stores):  # noqa: F811
    response = clients(two_stores.alice).put(
        url(two_stores.store_a), json={**DEFAULTS, "min_margin_percent": 12.5}
    )
    assert response.status_code == 422


def test_non_member_gets_404(clients, two_stores, test_db):  # noqa: F811
    bob = clients(two_stores.bob)
    assert bob.get(url(two_stores.store_a)).status_code == 404
    assert bob.put(url(two_stores.store_a), json=DEFAULTS).status_code == 404
    with psycopg.connect(test_db.admin) as conn:
        assert conn.execute("SELECT count(*) FROM core.store_settings").fetchone() == (0,)


@pytest.mark.anyio
async def test_load_settings(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        conn.execute(
            "INSERT INTO core.store_settings (store_id, min_margin_percent) VALUES (%s, 20)",
            (two_stores.store_b,),
        )
    engine = create_async_engine(sqlalchemy_url(test_db.app), poolclass=NullPool)
    async with store_session(two_stores.store_a, engine) as conn:
        assert await load_settings(conn) == StoreSettings()  # B's row is invisible
    async with store_session(two_stores.store_b, engine) as conn:
        assert (await load_settings(conn)).min_margin_percent == Decimal("20")
    await engine.dispose()


def test_store_a_cannot_read_or_write_store_b_settings(test_db, two_stores):
    """Row-Level Security on core.store_settings, as the API's own database role."""
    with psycopg.connect(test_db.admin) as conn:
        for store in (two_stores.store_a, two_stores.store_b):
            conn.execute("INSERT INTO core.store_settings (store_id) VALUES (%s)", (store,))
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT store_id FROM core.store_settings") == {two_stores.store_a}
        changed = conn.execute(
            "UPDATE core.store_settings SET cover_target_days = 1 WHERE store_id = %s",
            (two_stores.store_b,),
        )
        assert changed.rowcount == 0
        conn.execute("DELETE FROM core.store_settings WHERE store_id = %s", (two_stores.store_a,))
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.store_settings (store_id) VALUES (%s)", (two_stores.store_b,)
            )
        conn.rollback()
