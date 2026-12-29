"""core.ad_periods: the ads the owner says he ran, for "sales before vs during" (M-4.3).

Stage 0 of intent §11: we are not connected to any ad platform, so the owner marks the
days himself (product, first and last day, optionally the budget and where the ad ran).
app/promote/compare.py then compares the product's sales in those days with the same
number of days right before. The system slowly gains real data about ads this way.

- ends_on may be in the future: the ad is still running (the comparison stops at
  yesterday). ends_on >= starts_on.
- budget is optional (NULL = not given), money as NUMERIC(18,4), > 0.
- note_code is a code from a short list (where the ad ran), never free text.
- No UPDATE for the API: a wrong period is deleted and marked again.

Store data, so: store_id + ENABLE / FORCE Row-Level Security + the store_isolation
policy (as 0012). The product must belong to the same store: the API checks it inside
the store session (a foreign key alone does not, it ignores RLS).

Also: decision number names may now hold digits after the first character
(core.decision_numbers_are_valid, 0006: '^[a-z_]+$' -> '^[a-z_][a-z0-9_]*$'), for the
plan's promote number `units_sold_30d`. Only loosened: every name valid before is still
valid. The downgrade deletes the decisions whose number names hold a digit (they would
fail the old rule on their next update), then restores the old rule.

Revision ID: 0017
Revises: 0016
"""

from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def numbers_rule(name_pattern: str) -> str:
    """0006's function with another pattern for the names (the rest is unchanged)."""
    return f"""
        CREATE OR REPLACE FUNCTION core.decision_numbers_are_valid(numbers jsonb)
            RETURNS boolean LANGUAGE sql IMMUTABLE
            AS $$
                SELECT CASE
                    WHEN jsonb_typeof(numbers) IS DISTINCT FROM 'array' THEN false
                    ELSE NOT EXISTS (
                        SELECT 1
                        FROM jsonb_array_elements(numbers) AS e
                        WHERE (
                            jsonb_typeof(e) = 'object'
                            AND jsonb_typeof(e -> 'name') = 'string'
                            AND e ->> 'name' ~ '{name_pattern}'
                            AND jsonb_typeof(e -> 'value') = 'string'
                            AND e ->> 'value' ~ '^-?[0-9]+([.][0-9]+)?$'
                            AND jsonb_typeof(e -> 'unit') = 'string'
                            AND e ->> 'unit' IN ('ILS', 'units', 'days', 'percent')
                        ) IS NOT TRUE
                    )
                    AND (SELECT count(DISTINCT e ->> 'name') = count(*)
                         FROM jsonb_array_elements(numbers) AS e)
                END
            $$;
    """


def upgrade() -> None:
    op.execute(numbers_rule("^[a-z_][a-z0-9_]*$"))
    op.execute("""
        CREATE TABLE core.ad_periods (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            product_id  uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            starts_on   date NOT NULL,  -- store-local days, both included
            ends_on     date NOT NULL,
            budget      numeric(18, 4) CHECK (budget > 0),
            note_code   text CHECK (note_code IN
                            ('facebook', 'instagram', 'google', 'tiktok', 'other')),
            created_by  uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ad_periods_ends_after_start CHECK (ends_on >= starts_on)
        );
        CREATE INDEX ad_periods_store_starts_idx ON core.ad_periods (store_id, starts_on DESC);

        ALTER TABLE core.ad_periods ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.ad_periods FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.ad_periods
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        GRANT SELECT, INSERT, DELETE ON core.ad_periods TO aiaxon_app;
        REVOKE UPDATE, TRUNCATE ON core.ad_periods FROM aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE core.ad_periods;")
    # Decisions with a digit in a number name (units_sold_30d) would fail the old rule on
    # their next UPDATE (approve / reject) or a restore: they go with this migration.
    op.execute("""
        DELETE FROM core.decisions d WHERE EXISTS (
            SELECT 1 FROM jsonb_array_elements(d.numbers) AS e WHERE e ->> 'name' ~ '[0-9]');
    """)
    op.execute(numbers_rule("^[a-z_]+$"))
