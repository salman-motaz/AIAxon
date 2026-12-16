"""Login (M-1.1): password and Google sign-in on core.accounts, and core.sessions.

A session is what keeps a person logged in: after login the browser gets a
random token in a cookie, and every request sends it back. The database keeps
only the SHA-256 of that token, so someone who reads the database (a leaked
backup, for example) still cannot use the sessions in it.

Revision ID: 0008
Revises: 0007
"""

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        -- Argon2 hash of the password. NULL = the account signs in with Google only.
        ALTER TABLE core.accounts ADD COLUMN password_hash text;
        -- Google's id for the person ("sub"). It never changes, even if their email does.
        ALTER TABLE core.accounts ADD COLUMN google_sub text;
        CREATE UNIQUE INDEX accounts_google_sub_key ON core.accounts (google_sub);

        -- Who is logged in. Like core.accounts, this is not store data, so no store
        -- policy (RLS): a session must be found from the cookie before any store is chosen.
        CREATE TABLE core.sessions (
            token_hash bytea PRIMARY KEY,  -- sha256 of the cookie token, never the token itself
            account_id uuid NOT NULL REFERENCES core.accounts (id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            expires_at timestamptz NOT NULL
        );
        CREATE INDEX sessions_account_id_idx ON core.sessions (account_id);

        -- Default privileges from 0001 already cover new tables; written here so it is visible.
        GRANT SELECT, INSERT, UPDATE, DELETE ON core.sessions TO aiaxon_app;
    """)


def downgrade() -> None:
    op.execute("""
        DROP TABLE core.sessions;
        DROP INDEX core.accounts_google_sub_key;
        ALTER TABLE core.accounts DROP COLUMN google_sub;
        ALTER TABLE core.accounts DROP COLUMN password_hash;
    """)
