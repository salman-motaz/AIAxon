"""Webhooks, hourly catch-up and daily stock snapshots (S-1.4).

Revision ID: 0004
Revises: 0003
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- Every webhook Shopify sends us, saved before it is handled (raw first).
        -- We ask Shopify for ids only (includeFields), so no customer data arrives here.
        CREATE TABLE raw.webhook_events (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id     uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            topic        text NOT NULL,  -- e.g. orders/create
            delivery_key text NOT NULL,  -- the platform's event id: same on every retry
            payload      jsonb NOT NULL,
            received_at  timestamptz NOT NULL DEFAULT now(),
            processed_at timestamptz,    -- NULL = not handled yet
            error        text,
            UNIQUE (store_id, topic, delivery_key)  -- a retried delivery is saved once
        );
        CREATE INDEX webhook_events_unprocessed ON raw.webhook_events (store_id)
            WHERE processed_at IS NULL;

        -- Stock at the end of each day, per variant (platforms keep no stock history).
        -- Needed later by the forecast: a day with zero sales and zero stock is not
        -- a day without demand.
        CREATE TABLE core.stock_snapshots (
            store_id   uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            variant_id uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            day        date NOT NULL,  -- in the store's time zone
            available  integer NOT NULL,  -- all locations together
            taken_at   timestamptz NOT NULL DEFAULT now(),  -- last update during that day
            PRIMARY KEY (variant_id, day)
        );

        ALTER TABLE core.products ADD COLUMN deleted_at timestamptz;  -- deleted in the store
        -- The owner removed our app: its tokens no longer work, so stop syncing.
        ALTER TABLE core.stores ADD COLUMN disconnected_at timestamptz;

        ALTER TABLE core.sync_runs DROP CONSTRAINT sync_runs_kind_check;
        ALTER TABLE core.sync_runs ADD CONSTRAINT sync_runs_kind_check
            CHECK (kind IN ('history', 'catchup'));
    """)

    for table in ("raw.webhook_events", "core.stock_snapshots"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY store_isolation ON {table}
                USING (store_id = core.current_store_id())
                WITH CHECK (store_id = core.current_store_id());
        """)

    # Two narrow doors through Row-Level Security, for work that starts before a store
    # is known: a webhook says only the shop's address, and the hourly job must find the
    # stores to sync. SECURITY DEFINER runs them with the owner's rights; they return
    # store ids only, never store data. Everything after that uses store_session().
    op.execute("""
        CREATE FUNCTION core.store_id_for(p_platform text, p_platform_store_id text)
            RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, core
            AS $$ SELECT id FROM core.stores
                  WHERE platform = p_platform AND platform_store_id = p_platform_store_id $$;

        CREATE FUNCTION core.connected_store_ids()
            RETURNS SETOF uuid LANGUAGE sql STABLE SECURITY DEFINER
            SET search_path = pg_catalog, core
            AS $$ SELECT s.id FROM core.stores s
                  JOIN core.store_credentials c ON c.store_id = s.id
                  WHERE s.disconnected_at IS NULL $$;

        REVOKE ALL ON FUNCTION core.store_id_for(text, text) FROM PUBLIC;
        REVOKE ALL ON FUNCTION core.connected_store_ids() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION core.store_id_for(text, text) TO aiaxon_app;
        GRANT EXECUTE ON FUNCTION core.connected_store_ids() TO aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP FUNCTION core.connected_store_ids();
        DROP FUNCTION core.store_id_for(text, text);
        ALTER TABLE core.sync_runs DROP CONSTRAINT sync_runs_kind_check;
        ALTER TABLE core.sync_runs ADD CONSTRAINT sync_runs_kind_check
            CHECK (kind IN ('history'));
        ALTER TABLE core.stores DROP COLUMN disconnected_at;
        ALTER TABLE core.products DROP COLUMN deleted_at;
        DROP TABLE core.stock_snapshots;
        DROP TABLE raw.webhook_events;
    """)
