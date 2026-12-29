"""core.usage_events: what owners did on the website, to measure the beta (S-4.3, intent §8).

One row per click: which account, which store, what kind, and for a decision its id
and type. Ids and fixed codes only: no free text, no customer data (the CHECKs refuse
anything else in the two text columns).

kind: 'login' is allowed by the table but not written yet: a login has no store, and
this table holds store data only, so store-less events are not recorded.
'screen_opened' is the Decisions screen only (at most one per account per store per
hour, app/usage/record.py).

decision_id: SET NULL, so the click stays counted when a decision disappears with its
product.

Store data, so: store_id + ENABLE / FORCE Row-Level Security + the store_isolation
policy (as 0012). Append-only for the API's role: it may read and add, never change.

Revision ID: 0020
Revises: 0019
"""

from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.usage_events (
            id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            store_id      uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            account_id    uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            kind          text NOT NULL CHECK (kind IN ('login', 'decision_approved',
                              'decision_rejected', 'action_undone', 'action_owner_done',
                              'screen_opened')),
            decision_id   uuid REFERENCES core.decisions (id) ON DELETE SET NULL,
            decision_type text CHECK (decision_type IN
                              ('reorder', 'profit', 'dead_stock', 'promote')),
            at            timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX usage_events_store_idx ON core.usage_events (store_id, kind, at);
        CREATE INDEX usage_events_decision_idx ON core.usage_events (decision_id);

        ALTER TABLE core.usage_events ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.usage_events FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.usage_events
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        GRANT SELECT, INSERT ON core.usage_events TO aiaxon_app;
        REVOKE UPDATE, DELETE, TRUNCATE ON core.usage_events FROM aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE core.usage_events;")
