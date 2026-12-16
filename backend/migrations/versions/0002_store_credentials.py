"""Store credentials: encrypted platform access tokens, isolated per store.

Revision ID: 0002
Revises: 0001
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- Tokens are encrypted by the app (Fernet) before they get here: the database
        -- never sees them in plain text. Separate from core.stores so ordinary store
        -- queries never even load them.
        CREATE TABLE core.store_credentials (
            store_id                 uuid PRIMARY KEY REFERENCES core.stores (id) ON DELETE CASCADE,
            access_token_encrypted   bytea NOT NULL,
            access_token_expires_at  timestamptz,  -- NULL = does not expire
            refresh_token_encrypted  bytea,
            refresh_token_expires_at timestamptz,
            scopes                   text NOT NULL,
            updated_at               timestamptz NOT NULL DEFAULT now()
        );

        ALTER TABLE core.store_credentials ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.store_credentials FORCE ROW LEVEL SECURITY;
        -- Only inside the store's own session; not even its members' account session.
        CREATE POLICY store_isolation ON core.store_credentials
            USING (store_id = core.current_store_id())
            WITH CHECK (store_id = core.current_store_id());
    """)


def downgrade() -> None:
    op.execute("DROP TABLE core.store_credentials;")
