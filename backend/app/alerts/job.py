"""Send the alerts of one store's urgent decisions (S-3.5).

Runs right after the reorder decisions are refreshed (app/worker.py). Safe to run
any number of times: an event (store, 'run_out', variant, decision) is claimed in
core.alert_events before its emails are sent, and the unique key refuses a second
claim. One event = one email to each member of the store.

If not one email of an event went out (the sender failed for every member), the
claim is removed so the next run tries again. If some went out, it stays: a
member is better missed once than mailed every night.
"""

import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.alerts.urgent import compose_email, is_urgent
from app.config import get_settings
from app.db import store_session
from app.email.base import EmailSender
from app.llm.explain import InventedNumberError, PromiseWordsError
from app.settings.store_settings import load_settings

log = logging.getLogger("aiaxon.alerts")


async def send_urgent_alerts(
    store_id: UUID, engine: AsyncEngine, sender: EmailSender, now: datetime
) -> dict:
    """Email every member about each urgent reorder not alerted yet. Returns counts."""
    counts = {"events": 0, "emails": 0}
    async with store_session(store_id, engine) as conn:
        # Switched off: nothing is claimed, so what is still urgent later is sent then.
        if not (await load_settings(conn)).alerts_enabled:
            return counts
        # RLS keeps only this store's memberships, so only its members' addresses.
        recipients = (
            await conn.scalars(
                text(
                    "SELECT a.email FROM core.store_members m"
                    " JOIN core.accounts a ON a.id = m.account_id ORDER BY a.email"
                )
            )
        ).all()
        decisions = (
            await conn.execute(
                text(
                    "SELECT d.id, d.product_id, d.variant_id, d.numbers,"
                    " p.title AS product_title, v.title AS variant_title"
                    " FROM core.decisions d"
                    " JOIN core.products p ON p.id = d.product_id"
                    " JOIN core.variants v ON v.id = d.variant_id"
                    " WHERE d.type = 'reorder' AND d.status = 'pending'"
                    " AND d.reason IS NOT NULL"
                    " ORDER BY d.created_at, d.id"
                )
            )
        ).all()
    if not recipients:
        return counts

    base = get_settings().app_base_url.rstrip("/")
    link = f"{base}/?tab=decisions&store={store_id}"
    for d in decisions:
        numbers = {n["name"]: n["value"] for n in d.numbers}
        if not is_urgent(numbers):
            continue
        try:
            subject, body = compose_email(d.product_title, d.variant_title, numbers, link)
        except InventedNumberError as error:
            log.error("alert for decision %s refused, invented %s", d.id, error.numbers)
            continue
        except PromiseWordsError as error:
            # The matched words only, never the title or the text.
            log.error("alert for decision %s refused, promise words %s", d.id, error.words)
            continue

        async with store_session(store_id, engine) as conn:
            event_id = await conn.scalar(
                text(
                    "INSERT INTO core.alert_events"
                    " (store_id, kind, product_id, variant_id, decision_id, created_at)"
                    " VALUES (:store, 'run_out', :product, :variant, :decision, :now)"
                    " ON CONFLICT ON CONSTRAINT alert_events_once DO NOTHING RETURNING id"
                ),
                {
                    "store": store_id,
                    "product": d.product_id,
                    "variant": d.variant_id,
                    "decision": d.id,
                    "now": now,
                },
            )
        if event_id is None:
            continue  # alerted before

        sent = 0
        for address in recipients:
            try:
                await sender.send(address, subject, body)
                sent += 1
            except Exception as error:
                # The class only: a provider's message could hold the address or a key.
                log.warning("alert email failed (%s)", type(error).__name__)
        if sent == 0:
            async with store_session(store_id, engine) as conn:
                await conn.execute(
                    text("DELETE FROM core.alert_events WHERE id = :id"), {"id": event_id}
                )
            continue
        counts["events"] += 1
        counts["emails"] += sent
    return counts
