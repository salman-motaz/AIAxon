"""mart.daily_sales: one row per variant per day, with stock-out and closed days (S-2.1).

`mart` holds results computed from `core`; this table is rebuilt from scratch
for a store after each sync (app/sales/daily_job.py), so it is never edited by hand.

Revision ID: 0005
Revises: 0004
"""

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE mart.daily_sales (
            store_id       uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            variant_id     uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            product_id     uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            day            date NOT NULL,  -- in the store's time zone
            units_sold     integer NOT NULL,
            orders         integer NOT NULL,
            net_sales      numeric(18, 4) NOT NULL,  -- without VAT, after discounts
            units_returned integer NOT NULL,
            returns_value  numeric(18, 4) NOT NULL,  -- without VAT
            stock_end      integer,                  -- from a stock snapshot, if one exists
            stock_status   text NOT NULL CHECK (stock_status IN
                               ('in_stock', 'out_of_stock', 'likely_out', 'unknown')),
            store_closed   boolean NOT NULL,
            PRIMARY KEY (variant_id, day)
        );
        CREATE INDEX daily_sales_store_day_idx ON mart.daily_sales (store_id, day);

        ALTER TABLE mart.daily_sales ENABLE ROW LEVEL SECURITY;
        ALTER TABLE mart.daily_sales FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON mart.daily_sales
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());
    """)


def downgrade() -> None:
    op.execute("DROP TABLE mart.daily_sales;")
