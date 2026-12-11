"""Database base: schemas, accounts / stores / members, Row-Level Security per store.

Revision ID: 0001
Revises:
"""

import os

from alembic import op
from psycopg import sql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# The role the API connects as. Not the owner of any table and NOBYPASSRLS,
# so Row-Level Security always applies to it.
APP_ROLE = "aiaxon_app"


def create_app_role() -> None:
    bind = op.get_bind()
    exists = bind.exec_driver_sql("SELECT 1 FROM pg_roles WHERE rolname = %s", (APP_ROLE,))
    if exists.first():
        return  # roles belong to the whole server, so another database may have made it
    password = os.environ["APP_DB_PASSWORD"]
    statement = sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD {}").format(
        sql.Identifier(APP_ROLE), sql.Literal(password)
    )
    # psycopg builds the statement on the client; the password is never printed or logged.
    bind.connection.dbapi_connection.execute(statement)


def upgrade() -> None:
    create_app_role()

    op.execute("""
        CREATE SCHEMA raw;   -- platform data exactly as received
        CREATE SCHEMA core;  -- cleaned data the system works with
        CREATE SCHEMA mart;  -- results computed from core (forecasts, profit, ...)

        -- Which store / account the current transaction works for.
        -- Set with set_config(..., true) at the start of a transaction (see app/db.py).
        -- Not set -> NULL -> every store policy matches no rows (fails closed).
        CREATE FUNCTION core.current_store_id() RETURNS uuid
            LANGUAGE sql STABLE
            AS $$ SELECT NULLIF(current_setting('app.current_store_id', true), '')::uuid $$;

        CREATE FUNCTION core.current_account_id() RETURNS uuid
            LANGUAGE sql STABLE
            AS $$ SELECT NULLIF(current_setting('app.current_account_id', true), '')::uuid $$;

        -- A person who logs in. Login details (password hash, Google) come in M-1.1.
        -- Not store data, so no store policy: login must find an account by email
        -- before any store is chosen.
        CREATE TABLE core.accounts (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            email        text NOT NULL,
            display_name text,
            created_at   timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX accounts_email_key ON core.accounts (lower(email));

        -- A connected online store. Not tied to Shopify: `platform` says which one.
        CREATE TABLE core.stores (
            id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            platform          text NOT NULL CHECK (platform IN ('shopify')),
            platform_store_id text NOT NULL,  -- e.g. aiaxon-dev.myshopify.com
            name              text NOT NULL,
            currency          char(3) NOT NULL DEFAULT 'ILS',
            timezone          text NOT NULL DEFAULT 'Asia/Jerusalem',
            created_at        timestamptz NOT NULL DEFAULT now(),
            UNIQUE (platform, platform_store_id)
        );

        -- Who can work on which store. Everyone has the same permissions (intent §3).
        CREATE TABLE core.store_members (
            store_id   uuid NOT NULL REFERENCES core.stores (id) ON DELETE CASCADE,
            account_id uuid NOT NULL REFERENCES core.accounts (id) ON DELETE CASCADE,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (store_id, account_id)
        );
        CREATE INDEX store_members_account_id_idx ON core.store_members (account_id);

        -- Row-Level Security. FORCE makes it apply to the table owner too.
        ALTER TABLE core.stores ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.stores FORCE ROW LEVEL SECURITY;
        ALTER TABLE core.store_members ENABLE ROW LEVEL SECURITY;
        ALTER TABLE core.store_members FORCE ROW LEVEL SECURITY;

        -- Inside a store session: only that store's memberships.
        -- Inside an account session: only that account's own memberships (to list its stores).
        -- Writing: only rows of the current store.
        CREATE POLICY store_isolation ON core.store_members
            USING (store_id = core.current_store_id()
                   OR account_id = core.current_account_id())
            WITH CHECK (store_id = core.current_store_id());

        -- Inside a store session: only that store.
        -- Inside an account session: only stores the account is a member of.
        CREATE POLICY store_isolation ON core.stores
            USING (id = core.current_store_id()
                   OR id IN (SELECT store_id FROM core.store_members
                             WHERE account_id = core.current_account_id()))
            WITH CHECK (id = core.current_store_id());
    """)

    op.execute(f"""
        GRANT USAGE ON SCHEMA raw, core, mart TO {APP_ROLE};
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA raw, core, mart TO {APP_ROLE};
        -- Tables made by later migrations get the same rights automatically.
        ALTER DEFAULT PRIVILEGES IN SCHEMA raw, core, mart
            GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE};
        ALTER DEFAULT PRIVILEGES IN SCHEMA raw, core, mart
            GRANT USAGE, SELECT ON SEQUENCES TO {APP_ROLE};
    """)


def downgrade() -> None:
    # The app role is kept: it belongs to the whole server, other databases may use it.
    op.execute("DROP SCHEMA mart, core, raw CASCADE;")
