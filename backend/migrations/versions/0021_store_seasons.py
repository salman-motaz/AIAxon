"""mart.store_seasons: each store's own season per product, learned from its history
(S-5.2, intent §6 type 5).

One row per product that has a clear season in THIS store (app/seasons/learn.py):
which months its sales rise (start..end, may wrap the new year: Nov..Feb is 11..2),
by how much (uplift = the mean seasonal index of those months, 2 places), from how
many months of history, and on which day it was learned. A product with less than 12
months of history, or no clear season, has no row.

Like mart.forecasts, the job (app/seasons/learn_job.py) replaces a store's rows every
night, so the table is never edited by hand.

Store data, so: store_id + ENABLE / FORCE Row-Level Security + the store_isolation
policy (as 0007).

Revision ID: 0021
Revises: 0020
"""

from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE mart.store_seasons (
            store_id           uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            product_id         uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            season_start_month smallint NOT NULL CHECK (season_start_month BETWEEN 1 AND 12),
            season_end_month   smallint NOT NULL CHECK (season_end_month BETWEEN 1 AND 12),
            uplift             numeric(6, 2) NOT NULL CHECK (uplift >= 1.5),
            months_of_history  smallint NOT NULL CHECK (months_of_history BETWEEN 12 AND 24),
            made_on            date NOT NULL,  -- the store-local day it was learned
            PRIMARY KEY (store_id, product_id)
        );

        ALTER TABLE mart.store_seasons ENABLE ROW LEVEL SECURITY;
        ALTER TABLE mart.store_seasons FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON mart.store_seasons
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());
    """)


def downgrade() -> None:
    op.execute("DROP TABLE mart.store_seasons;")
