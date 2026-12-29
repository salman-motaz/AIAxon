"""FAKE email: "sending" writes the email into core.email_outbox. Nothing is sent.

`make mailbox` shows the outbox in the local demo. An outbox row belongs to the
store the alert is about (Row-Level Security), so the sender is made per store.
"""

import logging
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.config import Settings
from app.db import store_session
from app.email.base import EmailSender

log = logging.getLogger("aiaxon.email")


def masked(address: str) -> str:
    """ "alice@example.com" -> "a***@example.com": enough to follow, not the address."""
    name, at, domain = address.partition("@")
    return f"{name[:1]}***{at}{domain}"


class OutboxEmail:
    """FAKE EmailSender: the email is saved in the database, never delivered."""

    def __init__(self, store_id: UUID, engine: AsyncEngine):
        self.store_id, self.engine = store_id, engine

    async def send(self, to: str, subject: str, body: str) -> None:
        async with store_session(self.store_id, self.engine) as conn:
            await conn.execute(
                text(
                    "INSERT INTO core.email_outbox (store_id, to_address, subject, body)"
                    " VALUES (:store, :to, :subject, :body)"
                ),
                {"store": self.store_id, "to": to, "subject": subject, "body": body},
            )
        log.info("email queued to %s", masked(to))


def get_email_sender(settings: Settings, store_id: UUID, engine: AsyncEngine) -> EmailSender:
    """The sender EMAIL_PROVIDER names, for one store's emails."""
    if settings.email_provider == "outbox":
        return OutboxEmail(store_id, engine)
    raise ValueError(f"unknown EMAIL_PROVIDER: {settings.email_provider!r}")
