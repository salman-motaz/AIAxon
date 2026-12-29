"""Email alerts (S-3.5): which events were already alerted, and the FAKE mail outbox.

core.alert_events is the memory that makes an alert go out once: the job inserts
the event before it sends, and the unique key (store, kind, variant, decision)
refuses a second one, also when two runs happen at the same moment.
decision_id has no foreign key on purpose: a decision that no longer holds is
deleted (app/decisions/refresh.py), and the history of what was sent stays.

core.email_outbox is where the FAKE sender puts emails instead of sending them
(app/email/outbox.py).

Both are store data: store_id + Row-Level Security (ADR-0002).

Revision ID: 0015
Revises: 0014
"""

from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.alert_events (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            kind        text NOT NULL CHECK (kind IN ('run_out')),
            product_id  uuid NOT NULL REFERENCES core.products (id) ON DELETE CASCADE,
            variant_id  uuid NOT NULL REFERENCES core.variants (id) ON DELETE CASCADE,
            decision_id uuid NOT NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT alert_events_once UNIQUE (store_id, kind, variant_id, decision_id)
        );

        CREATE TABLE core.email_outbox (
            id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id   uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            to_address text NOT NULL,
            subject    text NOT NULL,
            body       text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX email_outbox_store_idx ON core.email_outbox (store_id, created_at);
    """)
    for table in ("core.alert_events", "core.email_outbox"):
        op.execute(f"""
            ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
            ALTER TABLE {table} FORCE ROW LEVEL SECURITY;
            CREATE POLICY store_isolation ON {table}
                USING (store_id = core.current_store_id())
                WITH CHECK (store_id = core.current_store_id());
            -- Default privileges from 0001 already cover new tables; written so it is visible.
            GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO aiaxon_app;
        """)


def downgrade() -> None:
    op.execute("DROP TABLE core.email_outbox; DROP TABLE core.alert_events;")
