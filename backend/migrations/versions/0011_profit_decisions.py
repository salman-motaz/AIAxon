"""Profit decisions (M-2.3): a decision can name its product and its reason.

Type 2 decisions ("sold at a loss", "thin margin", intent §6) are about one product.
  product_id: the product the decision is about. NULL is allowed: other types may
              have no product (or not yet). ON DELETE CASCADE: a product removed from
              our copy takes its decisions with it.
  reason:     why the decision exists, a short code the website translates (i18n):
              'loss' or 'thin_margin' for profit decisions.

For type 'profit' both are required, and the reason must be one of the two.
The CHECK is added NOT VALID: PostgreSQL checks it on every INSERT and every UPDATE
from now on, but does not check the rows already there. The dev database has demo
profit decisions from scripts/seed_decisions.py with no product; NOT VALID keeps the
old decided (approved / rejected) ones instead of deleting data. An old demo profit
decision that is still PENDING and has no product can NOT be approved or rejected
any more (that UPDATE fails the CHECK): run `make seed-decisions` after
`make migrate`, it deletes the demo store's pending decisions and writes new ones
that have a product.

One pending decision per (store, type, product, reason): the nightly job can run
twice without making a duplicate, even if two runs ever overlapped. Rows with no
product (NULL) never clash with each other: in a UNIQUE index NULLs are all different.

Row-Level Security already covers core.decisions (0006): new columns need nothing.

Revision ID: 0011
Revises: 0010
"""

from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE core.decisions
            ADD COLUMN product_id uuid REFERENCES core.products (id) ON DELETE CASCADE,
            -- Lowercase letters and "_", like number names: the website's i18n key.
            ADD COLUMN reason text CHECK (reason ~ '^[a-z_]+$');

        -- "reason IN (...)" alone would let NULL through (NULL IN (...) is NULL, and a
        -- CHECK only refuses false), so NOT NULL is written out.
        ALTER TABLE core.decisions ADD CONSTRAINT decisions_profit_product_reason
            CHECK (
                type <> 'profit'
                OR (product_id IS NOT NULL
                    AND reason IS NOT NULL
                    AND reason IN ('loss', 'thin_margin'))
            ) NOT VALID;

        CREATE UNIQUE INDEX decisions_one_pending
            ON core.decisions (store_id, type, product_id, reason)
            WHERE status = 'pending';
    """)


def downgrade() -> None:
    op.execute("""
        DROP INDEX core.decisions_one_pending;
        ALTER TABLE core.decisions DROP CONSTRAINT decisions_profit_product_reason;
        ALTER TABLE core.decisions DROP COLUMN reason, DROP COLUMN product_id;
    """)
