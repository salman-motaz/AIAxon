"""The "alerts sent" list on the Settings screen (S-3.5). Read only.

GET /stores/{store_id}/alerts   the store's latest alert events, newest first
"""

from uuid import UUID

from fastapi import APIRouter
from sqlalchemy import text

from app.db import store_session
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["alerts"])

LATEST = 20


@router.get("/stores/{store_id}/alerts")
async def list_alerts(store_id: UUID, account_id: Account, engine: Engine) -> list[dict]:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        rows = await conn.execute(
            text(
                "SELECT e.kind, p.title AS product_title, v.title AS variant_title,"
                " e.created_at"
                " FROM core.alert_events e"
                " JOIN core.products p ON p.id = e.product_id"
                " JOIN core.variants v ON v.id = e.variant_id"
                " ORDER BY e.created_at DESC, p.title, e.id LIMIT :latest"
            ),
            {"latest": LATEST},
        )
        return [dict(row) for row in rows.mappings()]
