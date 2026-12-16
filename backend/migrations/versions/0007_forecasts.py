"""mart.forecasts: units expected to sell per variant per day, 28 days ahead (S-2.4).

Like mart.daily_sales, this table is rebuilt from scratch for a store by a
job (app/forecast/job.py), so it is never edited by hand. `method` and
`reason` say how each number was made, so the owner (and the committee) can
see when the simple 28-day average was used and why.

Revision ID: 0007
Revises: 0006
"""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE mart.forecasts (
            store_id   uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            variant_id uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            product_id uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            made_on    date NOT NULL,  -- first forecast day; forecast only from the days before it
            day        date NOT NULL,  -- the forecast day, in the store's time zone
            units      numeric(12, 4) NOT NULL CHECK (units >= 0),
            method     text NOT NULL CHECK (method IN ('model', 'average_28')),
            -- why the simple method was used; NULL when method = 'model'
            reason     text CHECK (reason IN
                           ('little_store_history', 'little_product_history', 'model_not_better')),
            CHECK ((method = 'model') = (reason IS NULL)),  -- a reason exactly when not the model
            PRIMARY KEY (variant_id, day)
        );
        CREATE INDEX forecasts_store_day_idx ON mart.forecasts (store_id, day);

        ALTER TABLE mart.forecasts ENABLE ROW LEVEL SECURITY;
        ALTER TABLE mart.forecasts FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON mart.forecasts
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());
    """)


def downgrade() -> None:
    op.execute("DROP TABLE mart.forecasts;")
