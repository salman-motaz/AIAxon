"""The purchase costs screen (M-1.4): see which variants have a cost, type costs,
or fill them in a CSV file (Excel / Google Sheets) and upload it.

GET  /stores/{store_id}/costs                       every variant with its cost (or none)
GET  /stores/{store_id}/costs/{variant_id}/history  one variant's costs, newest first
PUT  /stores/{store_id}/costs                       save typed costs
GET  /stores/{store_id}/costs/template.csv          the file to fill in
POST /stores/{store_id}/costs/csv                   upload the filled file

Saving is all or nothing: every cost is checked first, and one error saves none,
so the owner never has to guess which half of the list was saved.

Costs go out as decimal strings ("85.50") and come in as strings, never as JSON
numbers, which some programs turn into floats. Error details are codes, not
sentences: the website translates them (i18n).

Store data is read only inside store_session(store_id) (Row-Level Security),
after member_store_or_404 checked that the logged-in account is a member.
The content of cost files is never logged.
"""

import csv
import io
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.costs.costs import (
    FORMULA_START,
    MAX_CSV_ROWS,
    CostError,
    cost_text,
    parse_cost,
    read_costs_csv,
)
from app.costs.save import set_cost
from app.db import store_session
from app.stats.routes import Now, utc_text
from app.stores.routes import Account, Engine, member_store_or_404

router = APIRouter(tags=["costs"])

MAX_CSV_BYTES = 1_000_000  # 1 MB: 5000 rows fit easily; protects the server from huge uploads

# Variants of products still in the store (deleted_at IS NULL), each with its current
# cost if it has one (LEFT JOIN: no cost row -> cost NULL = missing).
VARIANTS_WITH_COST = """
    SELECT v.id AS variant_id, p.id AS product_id, p.title AS product_title,
           v.title AS variant_title, v.sku, p.status AS product_status,
           c.cost, c.source, c.valid_from, c.created_at AS entered_at
    FROM core.variants v
    JOIN core.products p ON p.id = v.product_id AND p.deleted_at IS NULL
    LEFT JOIN core.variant_costs c ON c.variant_id = v.id AND c.valid_to IS NULL
    ORDER BY p.title, v.title, v.id
"""


async def variants_with_cost(conn: AsyncConnection) -> list:
    return (await conn.execute(text(VARIANTS_WITH_COST))).all()


@router.get("/stores/{store_id}/costs")
async def list_costs(store_id: UUID, account_id: Account, engine: Engine) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        store = (
            (await conn.execute(text("SELECT currency, timezone FROM core.stores")))
            .mappings()
            .one()
        )
        rows = await variants_with_cost(conn)
    with_cost = sum(1 for row in rows if row.cost is not None)
    return {
        "currency": store["currency"],
        "timezone": store["timezone"],  # the screen shows dates in the store's time zone
        "counts": {"variants": len(rows), "with_cost": with_cost, "missing": len(rows) - with_cost},
        "variants": [
            {
                "variant_id": str(row.variant_id),
                "product_id": str(row.product_id),
                "product_title": row.product_title,
                "variant_title": row.variant_title,
                "sku": row.sku,
                "product_status": row.product_status,
                # None = no cost yet: the website marks it as missing (never shown as 0).
                "cost": None if row.cost is None else cost_text(row.cost),
                "source": row.source,
                "since": utc_text(row.valid_from),  # None = from the start (or no cost)
                "entered_at": utc_text(row.entered_at),
            }
            for row in rows
        ],
    }


@router.get("/stores/{store_id}/costs/{variant_id}/history")
async def cost_history(
    store_id: UUID, variant_id: UUID, account_id: Account, engine: Engine
) -> list[dict]:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        # RLS: another store's variant is simply not found here.
        found = await conn.scalar(
            text("SELECT 1 FROM core.variants WHERE id = :id"), {"id": variant_id}
        )
        if not found:
            raise HTTPException(404, "variant_not_found")
        rows = await conn.execute(
            text(
                "SELECT cost, source, valid_from, valid_to, created_at FROM core.variant_costs"
                " WHERE variant_id = :id"
                # Newest first; the first cost (valid_from NULL) goes last thanks to NULLS LAST.
                " ORDER BY valid_from DESC NULLS LAST, created_at DESC"
            ),
            {"id": variant_id},
        )
        return [
            {
                "cost": cost_text(row.cost),
                "source": row.source,
                "valid_from": utc_text(row.valid_from),
                "valid_to": utc_text(row.valid_to),
                "entered_at": utc_text(row.created_at),
            }
            for row in rows
        ]


class CostIn(BaseModel):
    variant_id: UUID
    # Text only: a JSON number (20.5) is refused with 422. A real cost is short.
    cost: StrictStr = Field(max_length=32)


class CostsIn(BaseModel):
    costs: list[CostIn] = Field(max_length=MAX_CSV_ROWS)


async def save_costs(
    conn: AsyncConnection,
    store_id: UUID,
    costs: list,
    source: str,
    account_id: UUID,
    now: datetime,
) -> tuple[int, int]:
    """Save already-checked costs in the caller's transaction. Returns (saved, unchanged)."""
    saved = 0
    # Always lock variants in the same order (by id), so two saves at once wait for
    # each other instead of deadlocking.
    for variant_id, cost in sorted(costs, key=lambda item: str(item[0])):
        if await set_cost(conn, store_id, variant_id, cost, source, account_id, now):
            saved += 1
    return saved, len(costs) - saved


async def store_variant_ids(conn: AsyncConnection) -> list[tuple[UUID, str | None]]:
    """(id, sku) of the variants the owner can give a cost to: products not deleted."""
    rows = await conn.execute(
        text(
            "SELECT v.id, v.sku FROM core.variants v"
            " JOIN core.products p ON p.id = v.product_id AND p.deleted_at IS NULL"
        )
    )
    return [(row.id, row.sku) for row in rows]


@router.put("/stores/{store_id}/costs")
async def put_costs(
    store_id: UUID, body: CostsIn, account_id: Account, engine: Engine, now: Now
) -> dict:
    """Costs typed by the owner. One transaction: all saved, or (any error) none."""
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        known = {variant_id for variant_id, _ in await store_variant_ids(conn)}
        errors, costs, seen = [], [], set()
        for item in body.costs:
            code = None
            if item.variant_id not in known:  # another store's variant is not found too (RLS)
                code = "not_found"
            elif item.variant_id in seen:
                code = "duplicate"
            else:
                try:
                    costs.append((item.variant_id, parse_cost(item.cost)))
                except CostError as error:
                    code = error.code
            seen.add(item.variant_id)
            if code:
                errors.append({"variant_id": str(item.variant_id), "code": code})
        if errors:
            raise HTTPException(422, {"errors": errors})
        saved, unchanged = await save_costs(conn, store_id, costs, "manual", account_id, now)
    return {"saved": saved, "unchanged": unchanged}


def safe_cell(value: str | None) -> str:
    """Formula guard: Excel runs a cell starting with "=" (or + - @) as a formula, which
    a product title could abuse. A leading apostrophe makes Excel show it as text."""
    value = value or ""
    return "'" + value if value.startswith(FORMULA_START) else value


@router.get("/stores/{store_id}/costs/template.csv")
async def costs_template(store_id: UUID, account_id: Account, engine: Engine) -> Response:
    """Every variant on one line, with its current cost (empty = missing), to fill in."""
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        rows = await variants_with_cost(conn)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["variant_id", "sku", "product", "variant", "cost"])
    for row in rows:
        writer.writerow(
            [
                row.variant_id,  # how the upload finds the variant again, exactly
                safe_cell(row.sku),
                safe_cell(row.product_title),
                safe_cell(row.variant_title),
                "" if row.cost is None else cost_text(row.cost),
            ]
        )
    # The BOM (﻿) at the start tells Excel the file is UTF-8, so Hebrew shows right.
    return Response(
        ("﻿" + out.getvalue()).encode(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="costs.csv"'},
    )


@router.post("/stores/{store_id}/costs/csv")
async def upload_costs_csv(
    store_id: UUID, request: Request, account_id: Account, engine: Engine, now: Now
) -> dict:
    """The filled-in file, sent as the raw request body (no multipart form needed)."""
    await member_store_or_404(account_id, store_id, engine)
    # Read in pieces and stop as soon as it is too big, instead of loading a huge body.
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_CSV_BYTES:
            raise HTTPException(413, "file_too_large")

    async with store_session(store_id, engine) as conn:
        result = read_costs_csv(data, await store_variant_ids(conn))
        if result.errors:
            errors = [{"line": error.line, "code": error.code} for error in result.errors]
            raise HTTPException(422, {"errors": errors})
        saved, unchanged = await save_costs(conn, store_id, result.costs, "csv", account_id, now)
    return {"saved": saved, "unchanged": unchanged, "skipped": result.skipped}
