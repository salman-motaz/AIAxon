"""The Invoices screen's API (S-4.2).

GET  /stores/{id}/invoices                the last invoices with their lines
POST /stores/{id}/invoices?file_name=     the file as the raw request body (PNG, JPEG,
                                          PDF or text, at most 5 MB) -> proposed lines
PUT  /stores/{id}/invoices/{invoice_id}/lines/{line_id}
     {action: "confirm", variant_id, unit_cost, quantity?} or {action: "skip"}

A cost is written ONLY by a "confirm" of one line, with the product and the cost the
owner sent (never the proposed ones silently), through app/costs/save.py like every
other cost, with source 'invoice'. Costs are per unit, without VAT.

Neither the file nor the text read from it is kept or logged (it may carry names, phone
numbers and tax ids): only the proposed product lines are saved. Reading is expensive, so
at most 2 uploads are read at once (503 ocr_busy, no queue), each for at most 60 seconds
(504 ocr_timeout). Error details are codes; the website translates them.

Store data is read only inside store_session(store_id) (Row-Level Security), after
member_store_or_404 checked that the logged-in account is a member.
"""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, StrictStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.config import Settings, get_settings
from app.costs.costs import CostError, cost_text, parse_cost
from app.costs.save import set_cost
from app.db import store_session
from app.invoices.match import Matcher, VariantName
from app.invoices.parse import ParsedLine, invoice_lines, number
from app.invoices.reader import (
    READ_DEADLINE_SECONDS,
    InvoiceReader,
    ReadError,
    get_invoice_reader,
)
from app.stats.routes import Now, utc_text
from app.stores.routes import Account, Engine, member_store_or_404

log = logging.getLogger("aiaxon.invoices")

router = APIRouter(prefix="/stores/{store_id}/invoices", tags=["invoices"])

MAX_FILE_BYTES = 5_000_000  # 5 MB (plan)
CONTENT_TYPES = {"image/png", "image/jpeg", "application/pdf", "text/plain"}
LISTED = 20
OCR_AT_ONCE = 2
# Read errors that are about limits, not about the file: answered at once, nothing saved.
REFUSED = {"image_too_large": 422, "ocr_timeout": 504}

# Its own threads, so reading invoices never takes those of other work (the forecasts).
ocr_threads = ThreadPoolExecutor(OCR_AT_ONCE, thread_name_prefix="ocr")
ocr_slots = asyncio.Semaphore(OCR_AT_ONCE)


async def read_file(reader: InvoiceReader, data: bytes, content_type: str) -> str:
    """reader.read in a thread, within the slots and the deadline above.

    A thread cannot be stopped, so its slot is freed when the thread really ends, not
    when the request gives up: otherwise abandoned reads would pile up.
    """
    if ocr_slots.locked():  # no await up to acquire(), so no one can slip in between
        raise HTTPException(503, "ocr_busy")
    await ocr_slots.acquire()
    work = asyncio.get_running_loop().run_in_executor(ocr_threads, reader.read, data, content_type)
    work.add_done_callback(lambda _: ocr_slots.release())
    try:
        return await asyncio.wait_for(asyncio.shield(work), READ_DEADLINE_SECONDS)
    except TimeoutError:
        work.add_done_callback(lambda done: done.exception())  # nobody else will look
        raise HTTPException(504, "ocr_timeout") from None


def propose(read_text: str, variants: list[VariantName]) -> list[tuple[ParsedLine, UUID | None]]:
    """The lines of the text, each with its proposed variant. CPU work, for a thread."""
    matcher = Matcher(variants)
    lines = invoice_lines(read_text.replace("\x00", ""))
    return [(line, matcher.match(line.description)) for line in lines]


def get_reader(settings: Annotated[Settings, Depends(get_settings)]) -> InvoiceReader:
    """The OCR reader (a dependency, so tests can replace it)."""
    return get_invoice_reader(settings)


Reader = Annotated[InvoiceReader, Depends(get_reader)]


def quantity_text(quantity) -> str:
    return f"{quantity.normalize():f}"


def line_answer(row) -> dict:
    return {
        "id": str(row.id),
        "line_no": row.line_no,
        "description": row.description,
        "quantity": quantity_text(row.quantity),
        "unit_cost": cost_text(row.unit_cost),
        "line_total": cost_text(row.line_total),
        "needs_check": row.needs_check,
        "variant_id": None if row.variant_id is None else str(row.variant_id),
        "status": row.status,
    }


async def invoice_answers(conn: AsyncConnection, invoice_id: UUID | None = None) -> list[dict]:
    """The newest invoices (or the one asked for), each with its lines."""
    invoices = (
        await conn.execute(
            text(
                "SELECT id, file_name, uploaded_at, status, reader FROM core.invoices"
                " WHERE CAST(:id AS uuid) IS NULL OR id = :id"
                " ORDER BY uploaded_at DESC, id LIMIT :limit"
            ),
            {"id": invoice_id, "limit": LISTED},
        )
    ).all()
    lines = (
        await conn.execute(
            text("SELECT * FROM core.invoice_lines WHERE invoice_id = ANY(:ids) ORDER BY line_no"),
            {"ids": [invoice.id for invoice in invoices]},
        )
    ).all()
    return [
        {
            "id": str(invoice.id),
            "file_name": invoice.file_name,
            "uploaded_at": utc_text(invoice.uploaded_at),
            "status": invoice.status,
            "reader": invoice.reader,
            "error": None,  # why nothing was read: only in the upload's own answer
            "lines": [line_answer(row) for row in lines if row.invoice_id == invoice.id],
        }
        for invoice in invoices
    ]


async def store_variants(conn: AsyncConnection) -> list[VariantName]:
    rows = await conn.execute(
        text(
            "SELECT v.id, p.title AS product_title, v.title, v.sku FROM core.variants v"
            " JOIN core.products p ON p.id = v.product_id AND p.deleted_at IS NULL"
        )
    )
    return [VariantName(r.id, r.product_title, r.title, r.sku) for r in rows]


@router.get("")
async def list_invoices(
    store_id: UUID, account_id: Account, engine: Engine, reader: Reader
) -> dict:
    await member_store_or_404(account_id, store_id, engine)
    async with store_session(store_id, engine) as conn:
        currency = await conn.scalar(text("SELECT currency FROM core.stores"))
        invoices = await invoice_answers(conn)
    # reader: the screen says when this is the FAKE one, which reads text files only.
    return {"reader": reader.name, "currency": currency, "invoices": invoices}


@router.post("", status_code=201)
async def upload_invoice(
    store_id: UUID,
    request: Request,
    account_id: Account,
    engine: Engine,
    now: Now,
    reader: Reader,
    file_name: Annotated[str, Query(max_length=500)] = "",
) -> dict:
    """Read the file and save what was read as PROPOSED lines. No cost is saved here.

    A file with nothing to confirm is recorded as 'failed', with the reason in `error`.
    """
    await member_store_or_404(account_id, store_id, engine)
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in CONTENT_TYPES:
        raise HTTPException(415, "unsupported_type")
    # Read in pieces and stop as soon as it is too big, instead of loading a huge body.
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_FILE_BYTES:
            raise HTTPException(413, "file_too_large")
    if not data:
        raise HTTPException(422, "file_empty")

    error_code = None
    read_text = ""
    try:
        # Outside any database transaction: it takes seconds.
        read_text = await read_file(reader, bytes(data), content_type)
    except ReadError as error:
        log.info("invoice not read (%s)", error)  # our own message, never the content
        if error.code in REFUSED:
            raise HTTPException(REFUSED[error.code], error.code) from None
        error_code = error.code
    name = "".join(c for c in file_name if c.isprintable()).strip()[:200] or "invoice"

    # Two short transactions with the parsing and matching between them, off the event
    # loop: neither the database nor other requests wait for it.
    async with store_session(store_id, engine) as conn:
        variants = await store_variants(conn)
    proposed = await asyncio.to_thread(propose, read_text, variants)
    if not proposed:
        error_code = error_code or "no_lines"

    async with store_session(store_id, engine) as conn:
        invoice_id = await conn.scalar(
            text(
                "INSERT INTO core.invoices (store_id, file_name, uploaded_at, uploaded_by,"
                " status, reader) VALUES (:store, :name, :now, :account, :status, :reader)"
                " RETURNING id"
            ),
            {
                "store": store_id,
                "name": name,
                "now": now,
                "account": account_id,
                "status": "read" if proposed else "failed",
                "reader": reader.name,
            },
        )
        for line_no, (line, variant_id) in enumerate(proposed, start=1):
            await conn.execute(
                text(
                    "INSERT INTO core.invoice_lines (store_id, invoice_id, line_no,"
                    " description, quantity, unit_cost, line_total, needs_check, variant_id)"
                    " VALUES (:store, :invoice, :line_no, :description, :quantity,"
                    " :unit_cost, :line_total, :needs_check,"
                    # NULL if a sync deleted the variant since it was matched.
                    " (SELECT id FROM core.variants WHERE id = :variant))"
                ),
                {
                    "store": store_id,
                    "invoice": invoice_id,
                    "line_no": line_no,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unit_cost": line.unit_cost,
                    "line_total": line.line_total,
                    "needs_check": line.needs_check,
                    "variant": variant_id,
                },
            )
        (answer,) = await invoice_answers(conn, invoice_id)
    return {**answer, "error": error_code}


class LineIn(BaseModel):
    action: Literal["confirm", "skip"]
    variant_id: UUID | None = None
    # Text, like a typed cost: a JSON number could arrive as a float.
    unit_cost: StrictStr | None = Field(default=None, max_length=32)
    quantity: StrictStr | None = Field(default=None, max_length=32)


@router.put("/{invoice_id}/lines/{line_id}")
async def decide_line(
    store_id: UUID,
    invoice_id: UUID,
    line_id: UUID,
    body: LineIn,
    account_id: Account,
    engine: Engine,
    now: Now,
) -> dict:
    """The owner's answer for ONE line. Confirm saves the cost; skip saves nothing."""
    await member_store_or_404(account_id, store_id, engine)
    cost = quantity = cost_error = None
    if body.action == "confirm":
        if body.variant_id is None:
            raise HTTPException(422, "variant_required")
        try:
            cost = parse_cost(body.unit_cost or "")
        except CostError as error:
            cost_error = error.code  # judged below, against what was read
        if body.quantity is not None and body.quantity.strip():  # empty = as read
            quantity = number(body.quantity.strip())
            if quantity is None or quantity <= 0:
                raise HTTPException(422, "quantity_invalid")

    async with store_session(store_id, engine) as conn:
        # The invoice row is locked first: two answers at once then run one after the
        # other, so the last one really sees that no line is waiting.
        await conn.execute(
            text("SELECT 1 FROM core.invoices WHERE id = :id FOR UPDATE"), {"id": invoice_id}
        )
        line = (
            await conn.execute(
                text(
                    "SELECT status, unit_cost FROM core.invoice_lines"
                    " WHERE id = :id AND invoice_id = :invoice"
                ),
                {"id": line_id, "invoice": invoice_id},
            )
        ).one_or_none()
        if line is None:  # also another store's line (RLS)
            raise HTTPException(404, "line_not_found")
        if line.status != "proposed":
            raise HTTPException(409, "line_already_decided")
        if cost_error:
            # The reader keeps up to 4 decimals; sent back unchanged, that is the cost the
            # owner saw and confirmed. A typed cost stays in agorot, like everywhere.
            read_before = cost_error == "too_many_decimals" and number(body.unit_cost.strip())
            if read_before != line.unit_cost:
                raise HTTPException(422, f"cost_{cost_error}")
            cost = line.unit_cost

        cost_changed = False
        if body.action == "confirm":
            if body.variant_id not in {v.variant_id for v in await store_variants(conn)}:
                raise HTTPException(404, "variant_not_found")
            cost_changed = await set_cost(
                conn, store_id, body.variant_id, cost, "invoice", account_id, now
            )
        row = (
            await conn.execute(
                text(
                    "UPDATE core.invoice_lines SET status = :status,"
                    " variant_id = coalesce(:variant, variant_id),"
                    " unit_cost = coalesce(:cost, unit_cost),"
                    " quantity = coalesce(:quantity, quantity),"
                    " confirmed_by = :account, confirmed_at = :now"
                    " WHERE id = :id RETURNING *"
                ),
                {
                    "status": "confirmed" if body.action == "confirm" else "skipped",
                    "variant": body.variant_id if body.action == "confirm" else None,
                    "cost": cost,
                    "quantity": quantity,
                    "account": account_id,
                    "now": now,
                    "id": line_id,
                },
            )
        ).one()
        invoice_status = await conn.scalar(
            text(
                "UPDATE core.invoices SET status = CASE WHEN EXISTS (SELECT 1 FROM"
                " core.invoice_lines WHERE invoice_id = :id AND status = 'proposed')"
                " THEN 'read' ELSE 'confirmed' END WHERE id = :id RETURNING status"
            ),
            {"id": invoice_id},
        )
    return {
        "line": line_answer(row),
        "invoice_status": invoice_status,
        "cost_changed": cost_changed,
    }
