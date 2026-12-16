"""Store invitations (M-1.2): a member invites someone by email to join the store.

The member gets a link with a long random token and sends it themselves (no email
service yet, intent §15). Like sessions (0008), only the token's SHA-256 is saved,
so a copy of the database does not give working invites.

An invite belongs to one store, so it is store data: store_id + Row-Level Security,
like every other store table (ADR-0002).

Revision ID: 0009
Revises: 0008
"""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE core.store_invites (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            store_id    uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            email       text NOT NULL,  -- kept as typed; compared with lower()
            token_hash  bytea NOT NULL UNIQUE,  -- sha256 of the link's token, never the token
            invited_by  uuid REFERENCES core.accounts (id) ON DELETE SET NULL,
            created_at  timestamptz NOT NULL DEFAULT now(),
            expires_at  timestamptz NOT NULL,
            accepted_at timestamptz,  -- NULL = still pending
            accepted_by uuid REFERENCES core.accounts (id) ON DELETE SET NULL
        );
        -- One pending invite per person per store: inviting again replaces the old one.
        CREATE UNIQUE INDEX store_invites_pending_email_key
            ON core.store_invites (store_id, lower(email)) WHERE accepted_at IS NULL;

        ALTER TABLE core.store_invites ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.store_invites FORCE ROW LEVEL SECURITY;
        CREATE POLICY store_isolation ON core.store_invites
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());

        -- Default privileges from 0001 already cover new tables; written here so it is visible.
        GRANT SELECT, INSERT, UPDATE, DELETE ON core.store_invites TO aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("DROP TABLE core.store_invites;")
