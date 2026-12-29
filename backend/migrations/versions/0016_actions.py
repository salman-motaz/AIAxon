"""Actions in the store (M-3.5, M-3.6): what an approved decision changed, its log, undo.

core.actions: one row per approved decision that does something (UNIQUE decision_id,
so a decision can never be carried out twice). `planned` is the exact target saved
before anything is written; `before` is the platform's values read just before the
change (the snapshot undo puts back); `after` is what the platform has right after it
(undo refuses if the store no longer has exactly that).

Statuses (Claude's call: 'planned' and 'running' are added to the architecture's list,
so a change being made is never mistaken for one that is done):
  price_change / discount / bundle: planned -> running -> done | failed | needs_check;
                                    done -> running (undo) -> undone | done | needs_check;
                                    needs_check -> (reconcile: read the store) done | failed
                                    | undone
  needs_check (fix round 1): we could not tell what the store has (a write failed and
  reading it back failed too). Nothing is guessed: the owner is told, and
  POST .../reconcile reads the store again and decides by comparing with before/after.
  ask_owner:                        waiting_owner -> owner_done

core.action_log: every step, append-only (the API's role may only read and add).
`details` holds prices and ids only, never a token.

core.stores.platform also allows 'demo' (FAKE platform, app/platforms/demo.py).

Revision ID: 0016
Revises: 0015
"""

from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE core.stores DROP CONSTRAINT stores_platform_check;
        ALTER TABLE core.stores ADD CONSTRAINT stores_platform_check
            CHECK (platform IN ('shopify', 'demo'));

        CREATE TABLE core.actions (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id     uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            -- SET NULL: a product deleted in the store takes its decisions with it, but
            -- the record of what we changed stays.
            decision_id  uuid REFERENCES core.decisions (id) ON DELETE SET NULL,
            kind         text NOT NULL
                         CHECK (kind IN ('price_change', 'discount', 'bundle', 'ask_owner')),
            status       text NOT NULL CHECK (status IN ('planned', 'running', 'waiting_owner',
                             'done', 'failed', 'undone', 'owner_done', 'needs_check')),
            planned      jsonb NOT NULL DEFAULT '{}',
            before       jsonb,
            after        jsonb,
            platform_ref text,  -- the platform's id of what we made (a bundle product)
            error        text,  -- a code (executor_disabled, write_failed ...), never a message
            created_at   timestamptz NOT NULL DEFAULT now(),
            -- Last change of the row, by the database clock: 'planned' / 'running' older
            -- than 10 minutes is shown as needs_check (stuck), never "changing..." forever.
            updated_at   timestamptz NOT NULL DEFAULT now(),
            done_at      timestamptz,
            undone_at    timestamptz,
            created_by   uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            done_by      uuid REFERENCES core.accounts (id) ON DELETE SET NULL,  -- "I did it"
            undone_by    uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            CONSTRAINT actions_one_per_decision UNIQUE (decision_id),
            CONSTRAINT actions_status_fits_kind CHECK (
                CASE WHEN kind = 'ask_owner' THEN status IN ('waiting_owner', 'owner_done')
                     ELSE status IN ('planned', 'running', 'done', 'failed', 'undone',
                                     'needs_check') END),
            CONSTRAINT actions_failed_has_error CHECK (status <> 'failed' OR error IS NOT NULL)
        );
        CREATE INDEX actions_store_created_idx ON core.actions (store_id, created_at DESC);

        CREATE TABLE core.action_log (
            id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            store_id  uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            action_id uuid NOT NULL REFERENCES core.actions (id) ON DELETE CASCADE,
            at        timestamptz NOT NULL DEFAULT now(),
            event     text NOT NULL,
            details   jsonb NOT NULL DEFAULT '{}'
        );
        CREATE INDEX action_log_action_idx ON core.action_log (action_id, id);
    """)
    for table in ("core.actions", "core.action_log"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY store_isolation ON {table}
                USING (store_id = core.current_store_id())
                WITH CHECK (store_id = core.current_store_id());
        """)
    # The record of changes is never rewritten or deleted by the API (intent §5).
    op.execute("""
        GRANT SELECT, INSERT, UPDATE ON core.actions TO aiaxon_app;
        REVOKE DELETE, TRUNCATE ON core.actions FROM aiaxon_app;
        GRANT SELECT, INSERT ON core.action_log TO aiaxon_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON core.action_log FROM aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE core.action_log;
        DROP TABLE core.actions;
        DELETE FROM core.stores WHERE platform = 'demo';
        ALTER TABLE core.stores DROP CONSTRAINT stores_platform_check;
        ALTER TABLE core.stores ADD CONSTRAINT stores_platform_check
            CHECK (platform IN ('shopify'));
    """)
