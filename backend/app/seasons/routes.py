"""The Seasons screen's API (S-3.1): season tags and lead time per product.

GET    /stores/{store_id}/seasons                 every product with its tag (or none),
                                                  its season learned in this store (or
                                                  none, S-5.2), and unconfirmed_count
                                                  (Decisions banner)
POST   /stores/{store_id}/seasons/suggest         queue the LLM suggestions
PUT    /stores/{store_id}/seasons/{product_id}    {"season": "winter"}: the owner's word
PUT    /stores/{store_id}/products/{product_id}/lead-time   {"lead_time_days": 21}
DELETE /stores/{store_id}/products/{product_id}/lead-time   back to the store's default

Every store query runs inside store_session(store_id) (Row-Level Security), after
member_store_or_404. Error details are codes the website translates.
"""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, StrictInt
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.db import store_session
from app.jobs import queue_season_suggestions
from app.platforms.demo import BUNDLE_TAG
from app.seasons.calendar import SEASONS
from app.settings.store_settings import load_settings
from app.stats.routes import Now
from app.stores.routes import Account, Engine, Queue, member_store_or_404

router = APIRouter(tags=["seasons"])


def product_of(row: dict) -> dict:
    """One product of the list. `learned` (S-5.2): when its sales rise in THIS store and
    by how much (mart.store_seasons), numbers from code, the uplift as text ("1.80");
    None when the store has less than a year of its history or no clear season."""
    start, end = row.pop("season_start_month"), row.pop("season_end_month")
    uplift, months = row.pop("uplift"), row.pop("months_of_history")
    row["learned"] = (
        None
        if start is None
        else {
            "start_month": start,
            "end_month": end,
            "uplift": str(uplift),
            "months_of_history": months,
        }
    )
    return row


@router.get("/stores/{store_id}/seasons")
async def list_seasons(store_id: UUID, account_id: Account, engine: Engine) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        settings = await load_settings(conn)
        rows = await conn.execute(
            text(
                # A row with no season (0018: the LLM was asked, no answer) is shown as
                # no tag: status and source only when there is a season.
                "SELECT p.id AS product_id, p.title, p.product_type, s.season,"
                " CASE WHEN s.season IS NULL THEN NULL ELSE s.status END AS status,"
                " CASE WHEN s.season IS NULL THEN NULL ELSE s.source END AS source,"
                " s.suggested_season, l.lead_time_days,"
                " ss.season_start_month, ss.season_end_month, ss.uplift, ss.months_of_history"
                " FROM core.products p"
                " LEFT JOIN core.product_seasons s ON s.product_id = p.id"
                " LEFT JOIN core.product_lead_times l ON l.product_id = p.id"
                " LEFT JOIN mart.store_seasons ss ON ss.product_id = p.id"
                " WHERE p.deleted_at IS NULL ORDER BY p.title, p.id"
            )
        )
        products = [product_of(dict(row)) for row in rows.mappings()]
        # Phase-3 review I-1: how many products the reorder guard cannot trust (no season
        # the owner confirmed): the products the reorder decisions read (ACTIVE, still in
        # the store, not our own bundles). A count from code, for the Decisions banner.
        unconfirmed = await conn.scalar(
            text(
                "SELECT count(*) FROM core.products p"
                " LEFT JOIN core.product_seasons s ON s.product_id = p.id"
                " WHERE p.deleted_at IS NULL AND p.status = 'ACTIVE'"
                " AND NOT (:bundle = ANY(p.tags))"
                " AND (s.status IS DISTINCT FROM 'confirmed' OR s.season IS NULL)"
            ),
            {"bundle": BUNDLE_TAG},
        )
        return {
            "default_lead_time_days": settings.default_lead_time_days,
            "unconfirmed_count": unconfirmed,
            "products": products,
        }


@router.post("/stores/{store_id}/seasons/suggest", status_code=202)
async def suggest(store_id: UUID, account_id: Account, engine: Engine, queue: Queue) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    await queue_season_suggestions(queue, store_id)
    return {"queued": True}


async def product_or_404(conn: AsyncConnection, product_id: UUID) -> None:
    """RLS shows only this store's products, so another store's id is "not found"."""
    found = await conn.scalar(
        text("SELECT 1 FROM core.products WHERE id = :id AND deleted_at IS NULL"),
        {"id": product_id},
    )
    if not found:
        raise HTTPException(404, "product_not_found")


class SeasonIn(BaseModel):
    season: str


@router.put("/stores/{store_id}/seasons/{product_id}")
async def confirm_season(
    store_id: UUID,
    product_id: UUID,
    body: SeasonIn,
    account_id: Account,
    engine: Engine,
    now: Now,
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    if body.season not in SEASONS:
        raise HTTPException(422, "invalid_season")
    async with store_session(store_id, engine) as conn:
        await product_or_404(conn, product_id)
        row = await conn.execute(
            text(
                "INSERT INTO core.product_seasons"
                " (store_id, product_id, season, source, status, updated_at, updated_by)"
                " VALUES (:store, :product, :season, 'owner', 'confirmed', :now, :account)"
                " ON CONFLICT (store_id, product_id) DO UPDATE SET season = EXCLUDED.season,"
                " source = 'owner', status = 'confirmed',"
                " updated_at = EXCLUDED.updated_at, updated_by = EXCLUDED.updated_by"
                " RETURNING product_id, season, status, source, suggested_season"
            ),
            {
                "store": store_id,
                "product": product_id,
                "season": body.season,
                "now": now,
                "account": account_id,
            },
        )
        return dict(row.mappings().one())


class LeadTimeIn(BaseModel):
    lead_time_days: StrictInt


@router.put("/stores/{store_id}/products/{product_id}/lead-time", status_code=204)
async def put_lead_time(
    store_id: UUID, product_id: UUID, body: LeadTimeIn, account_id: Account, engine: Engine
) -> Response:
    await member_store_or_404(account_id, store_id, engine)
    if not 1 <= body.lead_time_days <= 365:  # the same range as the store's default
        raise HTTPException(422, "invalid_lead_time_days")
    async with store_session(store_id, engine) as conn:
        await product_or_404(conn, product_id)
        await conn.execute(
            text(
                "INSERT INTO core.product_lead_times (store_id, product_id, lead_time_days)"
                " VALUES (:store, :product, :days)"
                " ON CONFLICT (store_id, product_id)"
                " DO UPDATE SET lead_time_days = EXCLUDED.lead_time_days"
            ),
            {"store": store_id, "product": product_id, "days": body.lead_time_days},
        )
    return Response(status_code=204)


@router.delete("/stores/{store_id}/products/{product_id}/lead-time", status_code=204)
async def delete_lead_time(
    store_id: UUID, product_id: UUID, account_id: Account, engine: Engine
) -> Response:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        await conn.execute(
            text("DELETE FROM core.product_lead_times WHERE product_id = :product"),
            {"product": product_id},
        )
    return Response(status_code=204)
