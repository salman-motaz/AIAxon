"""POST /webhooks/<platform>: a store platform tells us something changed.

A webhook is an HTTP request the platform sends to us on its own, e.g. "order
#1250 was created". Steps, kept short because Shopify waits only 5 seconds:

1. Check the signature on the raw body. Anyone can send us a request; only
   Shopify knows our client secret. Bad signature -> 401, nothing saved.
2. Find the store by its address (a narrow database function: it returns the
   id only, because Row-Level Security hides every store until one is chosen).
3. Save the event (raw first). A retried delivery of the same event is saved once.
4. Queue a job for the worker, and answer 200 at once.

If we answer anything but 2xx, Shopify tries again later, several times over
about 4 hours. The hourly catch-up covers anything still missed.
"""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import get_engine, store_session
from app.jobs import JobQueue, get_job_queue, queue_webhook
from app.platforms import get_platforms, platform_or_404
from app.platforms.base import InvalidWebhook, StorePlatform

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/{platform_name}")
async def receive_webhook(
    platform_name: str,
    request: Request,
    platforms: Annotated[dict[str, StorePlatform], Depends(get_platforms)],
    engine: Annotated[AsyncEngine, Depends(get_engine)],
    queue: Annotated[JobQueue, Depends(get_job_queue)],
) -> dict:
    platform = platform_or_404(platform_name, platforms)
    body = await request.body()  # the exact bytes: the signature is on them
    try:
        event = platform.verify_webhook(body, request.headers)
    except InvalidWebhook:
        raise HTTPException(401, "invalid_webhook") from None

    async with engine.connect() as conn:
        store_id = await conn.scalar(
            text("SELECT core.store_id_for(:p, :s)"),
            {"p": platform.name, "s": event.platform_store_id},
        )
    if store_id is None:
        # Signed by our app but for a store we don't have (e.g. removed). 200 stops retries.
        return {"ok": True, "ignored": "unknown_store"}

    async with store_session(store_id, engine) as conn:
        event_id = await conn.scalar(
            text("""
                INSERT INTO raw.webhook_events (store_id, topic, delivery_key, payload)
                VALUES (:store, :topic, :key, CAST(:payload AS jsonb))
                ON CONFLICT (store_id, topic, delivery_key) DO NOTHING
                RETURNING id
            """),
            {
                "store": store_id,
                "topic": event.topic,
                "key": event.delivery_key,
                "payload": json.dumps(event.payload, ensure_ascii=False),
            },
        )
    if event_id is not None:  # None = this event was already received
        await queue_webhook(queue, store_id, event_id)
    return {"ok": True}
