"""Full contribution margin (M-2.4): returns back in stock, shipping, payment fees.

New columns, filled by the sync (NULL on rows synced before M-2.4 = not known, until
the next history sync reads the orders again):
  core.orders.shipping_lines   how many shipping lines (deliveries) the order has;
                               0 = nothing shipped (picked up).
  core.orders.payment_fees     what the payment provider kept from the order. Shopify
                               reports it only for Shopify Payments; for any other
                               provider it stays NULL (not known), never 0.
  core.orders.shipping_refunded shipping money given back in refunds (VAT inside).
                               Refunded shipping leaves the order's shipping out of the
                               contribution (cancelled: no courier; returned: unknown
                               who paid the way back).
  core.refund_lines.restocked  did the returned units go back to stock? true = their
                               purchase cost comes back; false = the item is lost.

core.shipping_costs: what ONE delivery costs the owner (without VAT, store currency),
entered by the owner, because the platform knows what the customer paid for shipping
but not what the courier charges the store. A dated setting with history, exactly
like core.variant_costs (0010): the first value has valid_from NULL (it also covers
earlier sales); each change ends the current row and starts a new one, so past
contribution margins stay correct when the price changes.

Revision ID: 0012
Revises: 0011
"""

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

MONEY = "numeric(18, 4)"  # like every amount (0003): exact, never float


def upgrade() -> None:
    op.execute(f"""
        ALTER TABLE core.orders
            ADD COLUMN shipping_lines integer CHECK (shipping_lines >= 0),
            ADD COLUMN payment_fees {MONEY},
            ADD COLUMN shipping_refunded {MONEY};
        ALTER TABLE core.refund_lines ADD COLUMN restocked boolean;

        CREATE TABLE core.shipping_costs (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            cost        {MONEY} NOT NULL CHECK (cost >= 0),
            valid_from  timestamptz,  -- NULL = the first value: also for all earlier sales
            valid_to    timestamptz,  -- NULL = the current value
            entered_by  uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
        );
        -- At most one current value per store.
        CREATE UNIQUE INDEX shipping_costs_one_open ON core.shipping_costs (store_id)
            WHERE valid_to IS NULL;

        ALTER TABLE core.shipping_costs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.shipping_costs FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.shipping_costs
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        -- Default privileges from 0001 already cover new tables; written here so it is visible.
        GRANT SELECT, INSERT, UPDATE, DELETE ON core.shipping_costs TO aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE core.shipping_costs;
        ALTER TABLE core.refund_lines DROP COLUMN restocked;
        ALTER TABLE core.orders DROP COLUMN payment_fees, DROP COLUMN shipping_lines,
            DROP COLUMN shipping_refunded;
    """)
