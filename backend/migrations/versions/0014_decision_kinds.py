"""Decision kinds (S-3.4 / M-3.4): reorder decisions per variant, bundles with a partner.

New columns on core.decisions:
  variant_id          the variant a reorder decision is about (type 1 is per variant:
                      a size or colour runs out on its own). Only for type 'reorder'.
  related_product_id  the partner of a bundle (type 3b): the product that sells, sold
                      together with the dead one. Only for reason 'bundle', and never
                      the dead product itself.
Both ON DELETE CASCADE: a variant or partner removed from our copy takes its pending
question with it (it could no longer be carried out).

Allowed reasons per type (docs/prototype/plans/00-architecture.md "Decisions (0014)"):
  reorder     'reorder' (order N), 'reorder_capped' (smaller: season ending / falling)
  profit      'loss', 'thin_margin', 'stop_selling' (M-6.1), 'cost_rise' (S-6.2)
  dead_stock  'discount', 'bundle'
  promote     'promote'
A reason of another type is refused. Reorder, dead stock and promote decisions with NO
reason are still allowed: the demo rows of scripts/seed_decisions.py and older tests
have none. As soon as a reason is given, its product (and for reorder its variant)
must be there too. Profit keeps its rule from 0011 (product and reason required),
now with its two later reasons; NOT VALID for the same reason as in 0011.

One pending question per subject, whatever its reason (fix round 1): the reason of a
reorder can flip (reorder <-> reorder_capped) and a dead-stock one too (discount <->
bundle); the job then updates the same row, so the card, its id (and its alert, S-3.5)
stay the same.
  reorder     one pending per (store, product, variant)
  dead_stock  one pending per (store, product)
  others      one pending per (store, type, product, variant, reason), as in 0011.
              NULLS NOT DISTINCT (PostgreSQL 15+): a profit decision has no variant
              (NULL), and with NULLs distinct two of them would not clash.
Only decisions WITH a reason are in these indexes, so decisions about no product and
with no reason (demo rows) still never clash, as before.

season_unknown: a reorder for a product with no season tag at all (the LLM failed or
gave no answer): the guard could not check the season, so the card says so and the
confidence is low (fix round 1). Only reorder decisions can have it.

Row-Level Security already covers core.decisions (0006): new columns need nothing.

Revision ID: 0014
Revises: 0013
"""

from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE core.decisions
            ADD COLUMN variant_id uuid REFERENCES core.variants (id) ON DELETE CASCADE,
            ADD COLUMN related_product_id uuid REFERENCES core.products (id) ON DELETE CASCADE;

        ALTER TABLE core.decisions DROP CONSTRAINT decisions_profit_product_reason;
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_profit_product_reason
            CHECK (
                type <> 'profit'
                OR (product_id IS NOT NULL
                    AND reason IS NOT NULL
                    AND reason IN ('loss', 'thin_margin', 'stop_selling', 'cost_rise'))
            ) NOT VALID;

        -- A reason must belong to its type (NULL: no reason, see above).
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_reason_of_type
            CHECK (
                reason IS NULL
                OR (type = 'profit'
                    AND reason IN ('loss', 'thin_margin', 'stop_selling', 'cost_rise'))
                OR (type = 'reorder' AND reason IN ('reorder', 'reorder_capped'))
                OR (type = 'dead_stock' AND reason IN ('discount', 'bundle'))
                OR (type = 'promote' AND reason = 'promote')
            );

        -- A reorder question with a reason names its product and its variant.
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_reorder_variant
            CHECK (
                type <> 'reorder' OR reason IS NULL
                OR (product_id IS NOT NULL AND variant_id IS NOT NULL)
            );
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_variant_only_for_reorder
            CHECK (variant_id IS NULL OR type = 'reorder');

        -- A dead-stock question with a reason names its product; a bundle has a partner
        -- (and only a bundle has one), never the same product.
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_dead_stock_product
            CHECK (type <> 'dead_stock' OR reason IS NULL OR product_id IS NOT NULL);
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_bundle_partner
            CHECK (
                (related_product_id IS NOT NULL)
                    = (type = 'dead_stock' AND reason IS NOT DISTINCT FROM 'bundle')
                AND (related_product_id IS NULL OR related_product_id <> product_id)
            );

        ALTER TABLE core.decisions
            ADD COLUMN season_unknown boolean NOT NULL DEFAULT false,
            ADD CONSTRAINT decisions_season_unknown_only_for_reorder
                CHECK (NOT season_unknown OR type = 'reorder');

        DROP INDEX core.decisions_one_pending;
        CREATE UNIQUE INDEX decisions_one_pending
            ON core.decisions (store_id, type, product_id, variant_id, reason)
            NULLS NOT DISTINCT
            WHERE status = 'pending' AND reason IS NOT NULL
                AND type NOT IN ('reorder', 'dead_stock');
        CREATE UNIQUE INDEX decisions_one_pending_reorder
            ON core.decisions (store_id, product_id, variant_id)
            WHERE status = 'pending' AND reason IS NOT NULL AND type = 'reorder';
        CREATE UNIQUE INDEX decisions_one_pending_dead_stock
            ON core.decisions (store_id, product_id)
            WHERE status = 'pending' AND reason IS NOT NULL AND type = 'dead_stock';
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX core.decisions_one_pending_dead_stock;
        DROP INDEX core.decisions_one_pending_reorder;
        DROP INDEX core.decisions_one_pending;
        CREATE UNIQUE INDEX decisions_one_pending
            ON core.decisions (store_id, type, product_id, reason)
            WHERE status = 'pending';
        ALTER TABLE core.decisions
            DROP CONSTRAINT decisions_bundle_partner,
            DROP CONSTRAINT decisions_dead_stock_product,
            DROP CONSTRAINT decisions_variant_only_for_reorder,
            DROP CONSTRAINT decisions_reorder_variant,
            DROP CONSTRAINT decisions_reason_of_type,
            DROP CONSTRAINT decisions_profit_product_reason;
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_profit_product_reason
            CHECK (
                type <> 'profit'
                OR (product_id IS NOT NULL
                    AND reason IS NOT NULL
                    AND reason IN ('loss', 'thin_margin'))
            ) NOT VALID;
        ALTER TABLE core.decisions DROP COLUMN season_unknown,
            DROP COLUMN related_product_id, DROP COLUMN variant_id;
    """)
