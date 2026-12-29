"""Store settings, product season tags and lead times (S-3.1, used by types 1 and 3).

core.store_settings      one row per store, written the first time the owner saves. A
                         store with no row uses the defaults, which the code holds in
                         one place (app/settings/store_settings.py, the same values as
                         the column defaults here).
core.product_seasons     one season tag per product. status 'suggested' = the LLM's
                         guess, not yet checked; 'confirmed' = the owner said so.
                         suggested_season keeps what the LLM said after a correction.
core.product_lead_times  a supplier lead time for one product, when it differs from
                         the store's default.

The foreign keys do not check that the product belongs to the same store (PostgreSQL
checks them without Row-Level Security), so the API looks the product up inside the
store session first.

Revision ID: 0013
Revises: 0012
"""

from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

SEASONS = "('winter', 'summer', 'ramadan', 'holidays', 'back_to_school', 'all_year')"
STORE_TABLES = ["core.store_settings", "core.product_seasons", "core.product_lead_times"]


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE core.store_settings (
            store_id              uuid PRIMARY KEY REFERENCES core.stores (id) ON DELETE CASCADE,
            default_lead_time_days integer NOT NULL DEFAULT 7 CHECK (default_lead_time_days > 0),
            cover_target_days     integer NOT NULL DEFAULT 14 CHECK (cover_target_days > 0),
            min_margin_percent    numeric(5, 2) NOT NULL DEFAULT 15
                                  CHECK (min_margin_percent BETWEEN 0 AND 90),
            dead_stock_days       integer NOT NULL DEFAULT 60 CHECK (dead_stock_days > 0),
            max_discount_percent  numeric(5, 2) NOT NULL DEFAULT 30
                                  CHECK (max_discount_percent BETWEEN 1 AND 90),
            alerts_enabled        boolean NOT NULL DEFAULT true,
            updated_at            timestamptz NOT NULL DEFAULT now(),
            updated_by            uuid REFERENCES core.accounts (id) ON DELETE SET NULL
        );

        CREATE TABLE core.product_seasons (
            store_id         uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            product_id       uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            season           text NOT NULL CHECK (season IN {SEASONS}),
            source           text NOT NULL CHECK (source IN ('llm', 'owner')),
            status           text NOT NULL CHECK (status IN ('suggested', 'confirmed')),
            suggested_season text CHECK (suggested_season IN {SEASONS}),
            updated_at       timestamptz NOT NULL DEFAULT now(),
            updated_by       uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            PRIMARY KEY (store_id, product_id)
        );

        CREATE TABLE core.product_lead_times (
            store_id       uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            product_id     uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            lead_time_days integer NOT NULL CHECK (lead_time_days > 0),
            PRIMARY KEY (store_id, product_id)
        );
    """)
    for table in STORE_TABLES:
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY store_isolation ON {table}
                USING (store_id = core.current_store_id())
                WITH CHECK (store_id = core.current_store_id());
            GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO aiaxon_app;
        """)


def downgrade() -> None:
    for table in reversed(STORE_TABLES):
        op.execute(f"DROP TABLE {table};")
