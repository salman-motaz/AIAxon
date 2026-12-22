"""Row-Level Security: one store can never read or change another store's data.

These tests connect as `aiaxon_app`, the same role the API uses, and set the
store exactly as app/db.py does. Done-when of plan step F-0.6.
"""

from contextlib import contextmanager

import psycopg
import pytest
from psycopg.errors import InsufficientPrivilege


@contextmanager
def app_connection(test_db, store_id=None, account_id=None):
    """A transaction as the API's role, set to one store and/or account."""
    with psycopg.connect(test_db.app) as conn:
        if store_id:
            conn.execute("SELECT set_config('app.current_store_id', %s, true)", (str(store_id),))
        if account_id:
            conn.execute(
                "SELECT set_config('app.current_account_id', %s, true)", (str(account_id),)
            )
        yield conn


def ids(conn, query):
    return {row[0] for row in conn.execute(query).fetchall()}


def test_store_a_sees_only_its_own_store_and_members(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT id FROM core.stores") == {two_stores.store_a}
        assert ids(conn, "SELECT store_id FROM core.store_members") == {two_stores.store_a}


def test_store_a_cannot_read_store_b_even_by_id(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        rows = conn.execute(
            "SELECT * FROM core.stores WHERE id = %s", (two_stores.store_b,)
        ).fetchall()
        assert rows == []


def test_no_store_set_means_no_rows(test_db, two_stores):
    with app_connection(test_db) as conn:
        assert ids(conn, "SELECT id FROM core.stores") == set()
        assert ids(conn, "SELECT store_id FROM core.store_members") == set()


def test_store_a_cannot_insert_rows_for_store_b(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.store_members (store_id, account_id) VALUES (%s, %s)",
                (two_stores.store_b, two_stores.alice),
            )
        conn.rollback()


def test_store_a_cannot_change_or_delete_store_b(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        updated = conn.execute(
            "UPDATE core.stores SET name = 'hacked' WHERE id = %s", (two_stores.store_b,)
        )
        deleted = conn.execute(
            "DELETE FROM core.store_members WHERE store_id = %s", (two_stores.store_b,)
        )
        assert (updated.rowcount, deleted.rowcount) == (0, 0)


def test_store_a_cannot_move_its_row_to_store_b(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "UPDATE core.store_members SET store_id = %s WHERE store_id = %s",
                (two_stores.store_b, two_stores.store_a),
            )
        conn.rollback()


def test_store_setting_ends_with_the_transaction(test_db, two_stores):
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT id FROM core.stores") == {two_stores.store_a}
        conn.commit()  # a pooled connection goes back to the pool here
        assert ids(conn, "SELECT id FROM core.stores") == set()


def test_account_sees_only_its_own_stores(test_db, two_stores):
    with app_connection(test_db, account_id=two_stores.alice) as conn:
        assert ids(conn, "SELECT id FROM core.stores") == {two_stores.store_a}
        assert ids(conn, "SELECT account_id FROM core.store_members") == {two_stores.alice}


def test_app_role_cannot_bypass_or_switch_off_rls(test_db):
    with psycopg.connect(test_db.app) as conn:
        superuser, bypass = conn.execute(
            "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
        ).fetchone()
        assert (superuser, bypass) == (False, False)
        with pytest.raises(InsufficientPrivilege):
            conn.execute("ALTER TABLE core.stores DISABLE ROW LEVEL SECURITY")
        conn.rollback()


def test_every_table_with_store_data_has_rls(test_db):
    """Guard for the future: a new table with a store_id column and no RLS fails here."""
    with psycopg.connect(test_db.admin) as conn:
        tables = conn.execute("""
            SELECT c.oid::regclass::text, c.relrowsecurity, c.relforcerowsecurity,
                   EXISTS (SELECT 1 FROM pg_policy p WHERE p.polrelid = c.oid)
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname IN ('raw', 'core', 'mart')
              AND c.relkind IN ('r', 'p')
              AND (c.oid = 'core.stores'::regclass
                   OR EXISTS (SELECT 1 FROM pg_attribute a
                              WHERE a.attrelid = c.oid AND a.attname = 'store_id'
                                AND NOT a.attisdropped))
        """).fetchall()
    assert tables, "expected at least core.stores"
    missing = [
        name for name, enabled, forced, policy in tables if not (enabled and forced and policy)
    ]
    assert missing == [], (
        f"tables with store data but without enabled + forced RLS and a policy: {missing}"
    )


def test_store_a_cannot_read_store_b_forecasts(test_db, two_stores):
    """mart.forecasts (S-2.4): each store sees only the forecasts of its own variants."""
    with psycopg.connect(test_db.admin) as conn:  # owner: one product, variant, forecast per store
        for store, name in ((two_stores.store_a, "a"), (two_stores.store_b, "b")):
            product = conn.execute(
                "INSERT INTO core.products (store_id, platform_id, title, status)"
                " VALUES (%s, %s, 'Umbrella', 'ACTIVE') RETURNING id",
                (store, f"product-{name}"),
            ).fetchone()[0]
            variant = conn.execute(
                "INSERT INTO core.variants (store_id, product_id, platform_id, title, price,"
                " tracked) VALUES (%s, %s, %s, 'Default', 59.90, true) RETURNING id",
                (store, product, f"variant-{name}"),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO mart.forecasts (store_id, variant_id, product_id, made_on, day,"
                " units, method, reason)"
                " VALUES (%s, %s, %s, '2026-12-14', '2026-12-14', 1.5, 'average_28',"
                " 'model_not_better')",
                (store, variant, product),
            )
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT store_id FROM mart.forecasts") == {two_stores.store_a}


def test_store_a_cannot_write_a_forecast_for_store_b(test_db, two_stores):
    """Same table, write side: an INSERT with store B's store_id is refused."""
    with psycopg.connect(test_db.admin) as conn:
        product = conn.execute(
            "INSERT INTO core.products (store_id, platform_id, title, status)"
            " VALUES (%s, 'product-w', 'Umbrella', 'ACTIVE') RETURNING id",
            (two_stores.store_b,),
        ).fetchone()[0]
        variant = conn.execute(
            "INSERT INTO core.variants (store_id, product_id, platform_id, title, price,"
            " tracked) VALUES (%s, %s, 'variant-w', 'Default', 59.90, true) RETURNING id",
            (two_stores.store_b, product),
        ).fetchone()[0]
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO mart.forecasts (store_id, variant_id, product_id, made_on, day,"
                " units, method, reason)"
                " VALUES (%s, %s, %s, '2026-12-14', '2026-12-14', 1.5, 'average_28',"
                " 'model_not_better')",
                (two_stores.store_b, variant, product),
            )
        conn.rollback()


def test_store_a_cannot_read_or_write_store_b_costs(test_db, two_stores):
    """core.variant_costs (M-1.4): each store sees and writes only its own purchase costs."""
    variants = {}
    with psycopg.connect(test_db.admin) as conn:  # owner: one product, variant, cost per store
        for store, name in ((two_stores.store_a, "a"), (two_stores.store_b, "b")):
            product = conn.execute(
                "INSERT INTO core.products (store_id, platform_id, title, status)"
                " VALUES (%s, %s, 'Umbrella', 'ACTIVE') RETURNING id",
                (store, f"product-c{name}"),
            ).fetchone()[0]
            variants[name] = conn.execute(
                "INSERT INTO core.variants (store_id, product_id, platform_id, title, price,"
                " tracked) VALUES (%s, %s, %s, 'Default', 59.90, true) RETURNING id",
                (store, product, f"variant-c{name}"),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO core.variant_costs (store_id, variant_id, cost, source)"
                " VALUES (%s, %s, 20, 'manual')",
                (store, variants[name]),
            )
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        assert ids(conn, "SELECT store_id FROM core.variant_costs") == {two_stores.store_a}
        changed = conn.execute(
            "UPDATE core.variant_costs SET cost = 0 WHERE variant_id = %s", (variants["b"],)
        )
        assert changed.rowcount == 0
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            conn.execute(
                "INSERT INTO core.variant_costs (store_id, variant_id, cost, source)"
                " VALUES (%s, %s, 1, 'manual')",
                (two_stores.store_b, variants["b"]),
            )
        conn.rollback()
