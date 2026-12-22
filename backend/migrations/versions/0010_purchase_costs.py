"""Purchase costs (M-1.4): what the store pays for one unit of each variant.

core.variant_costs keeps every cost a variant ever had, with from / to dates, so
past profit stays correct when a cost changes (intent §7). The open row
(valid_to IS NULL) is the current cost. The first cost we learn for a variant has
valid_from NULL: it also applies to sales from before we knew it. Each later
change starts at the moment it was made.

Costs are per unit, WITHOUT VAT, in the store's currency. They come from the
store's own cost field ('store'), typed by the owner ('manual') or a CSV file
('csv'). Nothing is ever written back to the store.

core.variants.store_cost: the last value seen in the store's cost field. A sync
adds a history row only when that value really changed, so a cost the owner typed
stays until the store's cost actually changes (latest change wins).

Revision ID: 0010
Revises: 0009
"""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

MONEY = "numeric(18, 4)"  # like every amount (0003): exact, never float


def upgrade() -> None:
    op.execute(f"""
        CREATE TABLE core.variant_costs (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            variant_id  uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            cost        {MONEY} NOT NULL CHECK (cost >= 0),
            source      text NOT NULL CHECK (source IN ('store', 'manual', 'csv')),
            valid_from  timestamptz,  -- NULL = the first cost: also for all earlier sales
            valid_to    timestamptz,  -- NULL = the current cost
            entered_by  uuid REFERENCES core.accounts (id) ON DELETE SET NULL,  -- NULL: store
            created_at  timestamptz NOT NULL DEFAULT now(),
            CHECK (valid_to IS NULL OR valid_from IS NULL OR valid_to >= valid_from)
        );
        -- At most one current cost per variant.
        CREATE UNIQUE INDEX variant_costs_one_open ON core.variant_costs (variant_id)
            WHERE valid_to IS NULL;
        CREATE INDEX variant_costs_variant_id_idx ON core.variant_costs (variant_id);

        ALTER TABLE core.variant_costs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.variant_costs FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.variant_costs
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        -- Default privileges from 0001 already cover new tables; written here so it is visible.
        GRANT SELECT, INSERT, UPDATE, DELETE ON core.variant_costs TO aiaxon_app;

        -- NULL = the store's cost field is empty (or not read yet).
        ALTER TABLE core.variants ADD COLUMN store_cost {MONEY};
    """)


def downgrade() -> None:
    op.execute("""
        ALTER TABLE core.variants DROP COLUMN store_cost;
        DROP TABLE core.variant_costs;
    """)
