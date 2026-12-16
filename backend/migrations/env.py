"""Alembic entry point: connects as the database owner and runs migrations.

Migrations use ADMIN_DATABASE_URL (the owner role). The API itself never
does: it uses DATABASE_URL, the limited `aiaxon_app` role that RLS applies to.
"""

import os

from alembic import context
from sqlalchemy import create_engine, pool

from app.db import sqlalchemy_url

config = context.config


def run_migrations() -> None:
    url = config.get_main_option("sqlalchemy.url") or os.environ["ADMIN_DATABASE_URL"]
    engine = create_engine(sqlalchemy_url(url), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    # Offline mode prints SQL, and the first migration sets a password.
    raise SystemExit("Offline migrations are not supported.")
run_migrations()
