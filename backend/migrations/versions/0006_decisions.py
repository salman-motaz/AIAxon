"""core.decisions: decisions the system shows the owner to approve or reject (F-0.7).

Code computes a decision and every number in it; the LLM only explains it
later (F-0.8); the owner always says yes or no (intent §5). Carrying out an
approved decision in the store, undo and the change log come later (M-3.5).

Revision ID: 0006
Revises: 0005
"""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- Is `numbers` a list of {"name", "value", "unit"} with a decimal string value?
        -- Used by the CHECK on core.decisions below. Rules:
        --   * the whole thing is a JSON list (an empty list is fine);
        --   * every element is an object (not a list inside the list, not a bare value);
        --   * "name" is a string of lowercase letters and "_" (e.g. "profit_per_unit"),
        --     and no two numbers of one decision share a name: the explanation check
        --     (F-0.8) and the website's translations (i18n keys) find a number by its name;
        --   * "value" is a string, never a JSON number: a JSON number becomes a float
        --     in most programs, and money is never a float;
        --   * the value looks like a decimal number: "14.15", "-3", "66" (not "abc", "14,15");
        --   * "unit" is a string and one of the known units.
        -- IMMUTABLE: the answer depends only on the input, so PostgreSQL may use it in a CHECK.
        CREATE FUNCTION core.decision_numbers_are_valid(numbers jsonb) RETURNS boolean
            LANGUAGE sql IMMUTABLE
            AS $$
                SELECT CASE
                    -- Not a list at all: invalid (checked first: the next part needs a list).
                    WHEN jsonb_typeof(numbers) IS DISTINCT FROM 'array' THEN false
                    -- A list: valid only if no element breaks a rule ...
                    ELSE NOT EXISTS (
                        SELECT 1
                        FROM jsonb_array_elements(numbers) AS e  -- one row per element
                        WHERE (
                            jsonb_typeof(e) = 'object'
                            AND jsonb_typeof(e -> 'name') = 'string'
                            AND e ->> 'name' ~ '^[a-z_]+$'
                            AND jsonb_typeof(e -> 'value') = 'string'
                            AND e ->> 'value' ~ '^-?[0-9]+([.][0-9]+)?$'
                            AND jsonb_typeof(e -> 'unit') = 'string'
                            AND e ->> 'unit' IN ('ILS', 'units', 'days', 'percent')
                        -- IS NOT TRUE also catches NULL, which a missing field gives.
                        ) IS NOT TRUE
                    )
                    -- ... and every name is different (as many distinct names as numbers).
                    AND (SELECT count(DISTINCT e ->> 'name') = count(*)
                         FROM jsonb_array_elements(numbers) AS e)
                END
            $$;

        CREATE TABLE core.decisions (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            -- Recommendation types of intent §6:
            --   reorder    = type 1, stock and reorder (+ basic seasons)
            --   profit     = type 2, profit per product
            --   dead_stock = type 3, dead stock: discount or bundle
            --   promote    = type 4, which product to promote + ad break-even
            -- (type 5, advanced seasons, feeds type 1 and has no decisions of its own yet)
            type        text NOT NULL
                            CHECK (type IN ('reorder', 'profit', 'dead_stock', 'promote')),
            -- The numbers code computed, in reading order (a list: a jsonb object
            -- would not keep its key order), each value an exact decimal string:
            --   [{"name": "profit_per_unit", "value": "14.15",
            --     "unit": "ILS" | "units" | "days" | "percent"}, ...]
            -- The LLM may use only these numbers in its explanation (F-0.8).
            numbers     jsonb NOT NULL DEFAULT '[]'
                            CHECK (jsonb_typeof(numbers) = 'array'),
            -- Written later by the LLM from `numbers` only (F-0.8); empty until then.
            explanation text,
            -- How sure the system is (intent §5): levels, not a fake-precise percentage.
            confidence  text NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
            status      text NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'approved', 'rejected')),
            created_at  timestamptz NOT NULL DEFAULT now(),
            decided_at  timestamptz,
            decided_by  uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            -- A decision has a decision time exactly when it is no longer pending.
            CHECK ((status = 'pending') = (decided_at IS NULL)),
            -- Every number has a name, a decimal-string value and a known unit
            -- (the function above explains each rule).
            CONSTRAINT decisions_numbers_shape
                CHECK (core.decision_numbers_are_valid(numbers))
        );
        -- The owner's list: one store, filtered by status, newest first.
        CREATE INDEX decisions_store_status_created_idx
            ON core.decisions (store_id, status, created_at DESC);

        ALTER TABLE core.decisions ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.decisions FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.decisions
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE core.decisions;
        DROP FUNCTION core.decision_numbers_are_valid(jsonb);
    """)
