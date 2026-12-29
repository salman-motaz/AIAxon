"""Invoice upload and the owner's confirmation (S-4.2), on a real database.

Alice is a member of store A, Bob of store B. NOW = 2026-12-29 10:00 UTC.
The reader is the FAKE one (text uploads), except in the real Tesseract test.

Hand numbers: "מטען USB-C 10 40.00 400.00" -> quantity 10, unit cost 40.00, ok.
              "כיסוי 5 20.00 90.00"        -> needs_check (5 x 20 = 100, not 90).
"""

import io
import shutil
import struct
import threading
import zlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.errors import CheckViolation, InsufficientPrivilege
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.db import get_engine, sqlalchemy_url
from app.invoices.fake import FakeInvoiceReader
from app.invoices.routes import MAX_FILE_BYTES, get_reader
from app.invoices.tesseract import TesseractReader
from app.main import app
from app.stats.routes import get_now
from tests.test_costs_api import add_variant, cost_rows
from tests.test_store_isolation import app_connection

NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
INVOICE = "חשבונית מס 2041\nמטען USB-C 10 40.00 400.00\nכיסוי 5 20.00 90.00\n"


@pytest.fixture
def shop(test_db, two_stores):
    _, two_stores.charger = add_variant(test_db, two_stores.store_a, "מטען USB-C", sku="CHG-1")
    _, two_stores.case = add_variant(test_db, two_stores.store_a, "כיסוי", sku="CASE-1")
    _, two_stores.b_variant = add_variant(test_db, two_stores.store_b, "B charger")
    return two_stores


@pytest.fixture
def clients(test_db, shop, log_in):
    app.dependency_overrides[get_engine] = lambda: create_async_engine(
        sqlalchemy_url(test_db.app), poolclass=NullPool
    )
    app.dependency_overrides[get_now] = lambda: NOW
    app.dependency_overrides[get_reader] = lambda: FakeInvoiceReader()
    opened = []

    def make(account_id):
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        log_in(client, account_id)
        return client

    yield make
    for client in opened:
        client.__exit__(None, None, None)
    app.dependency_overrides.clear()


@pytest.fixture
def alice(clients, shop):
    return clients(shop.alice)


def upload(client, store_id, data=INVOICE, content_type="text/plain", name="inv.txt"):
    return client.post(
        f"/stores/{store_id}/invoices",
        params={"file_name": name},
        content=data.encode() if isinstance(data, str) else data,
        headers={"Content-Type": content_type},
    )


def decide(client, store_id, invoice, line, action="confirm", **body):
    return client.put(
        f"/stores/{store_id}/invoices/{invoice['id']}/lines/{line['id']}",
        json={"action": action, **body},
    )


def rows(test_db, query):
    with psycopg.connect(test_db.admin) as conn:
        return conn.execute(query).fetchall()


# ---- never a cost without the owner -------------------------------------------------


def test_an_upload_alone_never_saves_a_cost(alice, shop, test_db):
    response = upload(alice, shop.store_a)
    assert response.status_code == 201, response.text
    invoice = response.json()
    assert invoice["status"] == "read" and invoice["reader"] == "fake"
    first, second = invoice["lines"]
    assert (first["description"], first["quantity"], first["unit_cost"]) == (
        "מטען USB-C",
        "10",
        "40.00",
    )
    assert first["variant_id"] == str(shop.charger)  # proposed by title, not confirmed
    assert first["status"] == "proposed" and first["needs_check"] is False
    assert second["needs_check"] is True and second["line_total"] == "90.00"
    assert cost_rows(test_db) == []
    listed = alice.get(f"/stores/{shop.store_a}/invoices").json()
    assert listed["invoices"] == [invoice] and listed["reader"] == "fake"
    assert cost_rows(test_db) == []


def test_skipping_every_line_saves_no_cost(alice, shop, test_db):
    invoice = upload(alice, shop.store_a).json()
    for line in invoice["lines"]:
        answer = decide(alice, shop.store_a, invoice, line, action="skip")
        assert answer.status_code == 200, answer.text
    assert answer.json()["invoice_status"] == "confirmed"  # nothing left proposed
    assert cost_rows(test_db) == []


def test_confirming_one_line_saves_only_that_cost(alice, shop, test_db):
    invoice = upload(alice, shop.store_a).json()
    first, second = invoice["lines"]
    answer = decide(
        alice,
        shop.store_a,
        invoice,
        first,
        variant_id=str(shop.charger),
        unit_cost="41.50",
        quantity="12",
    )  # the owner corrected what was read
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["invoice_status"] == "read"  # one line is still proposed
    assert body["line"]["status"] == "confirmed"
    assert (body["line"]["unit_cost"], body["line"]["quantity"]) == ("41.50", "12")
    ((variant, cost, source, valid_from, valid_to, entered_by),) = cost_rows(test_db)
    assert (variant, cost, source) == (shop.charger, Decimal("41.50"), "invoice")
    assert (valid_from, valid_to, entered_by) == (None, None, shop.alice)
    assert rows(
        test_db,
        "SELECT confirmed_by, confirmed_at FROM core.invoice_lines WHERE status = 'confirmed'",
    ) == [(shop.alice, NOW)]
    costs = alice.get(f"/stores/{shop.store_a}/costs").json()["variants"]
    assert {v["source"] for v in costs} == {"invoice", None}

    # The last proposed line decided -> the invoice is confirmed.
    last = decide(alice, shop.store_a, invoice, second, action="skip")
    assert last.json()["invoice_status"] == "confirmed"
    assert len(cost_rows(test_db)) == 1


def test_a_line_is_decided_once(alice, shop, test_db):
    invoice = upload(alice, shop.store_a).json()
    line = invoice["lines"][0]
    body = {"variant_id": str(shop.charger), "unit_cost": "40.00"}
    assert decide(alice, shop.store_a, invoice, line, **body).status_code == 200
    again = decide(alice, shop.store_a, invoice, line, variant_id=str(shop.case), unit_cost="1")
    assert (again.status_code, again.json()["detail"]) == (409, "line_already_decided")
    skip = decide(alice, shop.store_a, invoice, line, action="skip")
    assert skip.status_code == 409
    assert len(cost_rows(test_db)) == 1


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"unit_cost": "40"}, 422, "variant_required"),
        ({"variant_id": "CHARGER"}, 422, "cost_empty"),
        ({"variant_id": "CHARGER", "unit_cost": "-1"}, 422, "cost_negative"),
        ({"variant_id": "CHARGER", "unit_cost": "1.234"}, 422, "cost_too_many_decimals"),
        ({"variant_id": "CHARGER", "unit_cost": "abc"}, 422, "cost_invalid"),
        ({"variant_id": "CHARGER", "unit_cost": "4", "quantity": "0"}, 422, "quantity_invalid"),
        ({"variant_id": "CHARGER", "unit_cost": "4", "quantity": "x"}, 422, "quantity_invalid"),
        ({"variant_id": "BOBS", "unit_cost": "40"}, 404, "variant_not_found"),
    ],
)
def test_a_bad_confirmation_saves_nothing(alice, shop, test_db, body, status, code):
    invoice = upload(alice, shop.store_a).json()
    names = {"CHARGER": str(shop.charger), "BOBS": str(shop.b_variant)}
    if "variant_id" in body:
        body = {**body, "variant_id": names[body["variant_id"]]}
    answer = decide(alice, shop.store_a, invoice, invoice["lines"][0], **body)
    assert (answer.status_code, answer.json()["detail"]) == (status, code)
    assert cost_rows(test_db) == []
    assert rows(test_db, "SELECT DISTINCT status FROM core.invoice_lines") == [("proposed",)]


def test_a_four_decimal_cost_can_be_confirmed_unchanged(alice, shop, test_db):
    invoice = upload(alice, shop.store_a, "Cable 3 12.3456 37.04").json()
    (line,) = invoice["lines"]
    changed = decide(
        alice, shop.store_a, invoice, line, variant_id=str(shop.case), unit_cost="12.3457"
    )
    assert changed.json()["detail"] == "cost_too_many_decimals"  # typed: agorot only
    same = decide(
        alice, shop.store_a, invoice, line, variant_id=str(shop.case), unit_cost=line["unit_cost"]
    )
    assert same.status_code == 200, same.text
    assert cost_rows(test_db)[0][1] == Decimal("12.3456")


def test_a_cleared_quantity_keeps_what_was_read(alice, shop):
    invoice = upload(alice, shop.store_a).json()
    answer = decide(
        alice, shop.store_a, invoice, invoice["lines"][0],
        variant_id=str(shop.charger), unit_cost="40", quantity="  ",
    )  # fmt: skip
    assert answer.status_code == 200, answer.text
    assert answer.json()["line"]["quantity"] == "10"


# ---- files --------------------------------------------------------------------------


def test_no_text_read_from_the_file_is_stored(alice, shop, test_db):
    """An invoice may carry names, phones and tax ids: only the product lines are kept."""
    header = "לקוח: ישראל ישראלי, טל 050-1234567, ע.מ 512345678\n"
    assert upload(alice, shop.store_a, header + INVOICE).status_code == 201
    columns = rows(
        test_db,
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'core' AND table_name = 'invoices' ORDER BY column_name",
    )
    assert [c for (c,) in columns] == [
        "file_name", "id", "reader", "status", "store_id", "uploaded_at", "uploaded_by",
    ]  # fmt: skip
    stored = str(rows(test_db, "SELECT i::text FROM core.invoices i"))
    stored += str(rows(test_db, "SELECT l::text FROM core.invoice_lines l"))
    for private in ("ישראל ישראלי", "050-1234567", "512345678"):
        assert private not in stored


def test_too_large_and_wrong_types_are_refused(alice, shop, test_db):
    too_big = upload(alice, shop.store_a, b"x" * (MAX_FILE_BYTES + 1))
    assert (too_big.status_code, too_big.json()["detail"]) == (413, "file_too_large")
    wrong = upload(alice, shop.store_a, b"<html>", "text/html")
    assert (wrong.status_code, wrong.json()["detail"]) == (415, "unsupported_type")
    empty = upload(alice, shop.store_a, b"")
    assert (empty.status_code, empty.json()["detail"]) == (422, "file_empty")
    assert rows(test_db, "SELECT 1 FROM core.invoices") == []


@pytest.mark.parametrize(
    ("data", "content_type", "error"),
    [
        (b"\x89PNG\r\n\x1a\nnot really", "image/png", "fake_reader_text_only"),
        ("no products here", "text/plain", "no_lines"),
    ],
)
def test_a_file_with_nothing_to_confirm_is_recorded_as_failed(
    alice, shop, test_db, data, content_type, error
):
    response = upload(alice, shop.store_a, data, content_type)
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["status"], body["error"], body["lines"]) == ("failed", error, [])
    assert rows(test_db, "SELECT status FROM core.invoices") == [("failed",)]


# ---- limits on reading (review I1) --------------------------------------------------


def png_header(width: int, height: int) -> bytes:
    """A PNG that only SAYS how large it is: enough for a size check, no pixels."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", b"") + chunk(b"IEND", b"")


@pytest.mark.parametrize("size", [(5000, 5000), (10000, 10000)])  # 25 and 100 million pixels
def test_a_huge_picture_is_refused(alice, shop, test_db, size):
    app.dependency_overrides[get_reader] = lambda: TesseractReader()
    response = upload(alice, shop.store_a, png_header(*size), "image/png")
    assert (response.status_code, response.json()["detail"]) == (422, "image_too_large")
    assert rows(test_db, "SELECT 1 FROM core.invoices") == []


@pytest.mark.skipif(shutil.which("pdfinfo") is None, reason="poppler is not installed")
def test_a_huge_pdf_page_is_refused(alice, shop):
    from PIL import Image

    out = io.BytesIO()
    # 1200 x 1200 pixels at 10 dpi = a page of 120 x 120 inches = 576 million at 200 dpi.
    Image.new("1", (1200, 1200), 1).save(out, "PDF", resolution=10)
    app.dependency_overrides[get_reader] = lambda: TesseractReader()
    response = upload(alice, shop.store_a, out.getvalue(), "application/pdf")
    assert (response.status_code, response.json()["detail"]) == (422, "image_too_large")


class SlowReader:
    """FAKE: reads only when the test lets it, to fill the OCR slots."""

    name = "fake"

    def __init__(self):
        self.go = threading.Event()
        self.started = threading.Semaphore(0)

    def read(self, data, content_type):
        self.started.release()
        assert self.go.wait(10)
        return INVOICE


def test_a_third_upload_while_two_are_read_is_busy(alice, shop, test_db):
    slow = SlowReader()
    app.dependency_overrides[get_reader] = lambda: slow
    with ThreadPoolExecutor(2) as pool:
        running = [pool.submit(upload, alice, shop.store_a) for _ in range(2)]
        try:
            for _ in running:
                assert slow.started.acquire(timeout=10)
            third = upload(alice, shop.store_a)
        finally:
            slow.go.set()
        assert [f.result().status_code for f in running] == [201, 201]
    assert (third.status_code, third.json()["detail"]) == (503, "ocr_busy")
    assert upload(alice, shop.store_a).status_code == 201  # the slots are free again


def test_a_read_over_the_deadline_stops_the_request(alice, shop, test_db, monkeypatch):
    monkeypatch.setattr("app.invoices.routes.READ_DEADLINE_SECONDS", 0.2)
    slow = SlowReader()
    app.dependency_overrides[get_reader] = lambda: slow
    try:
        response = upload(alice, shop.store_a)
    finally:
        slow.go.set()
    assert (response.status_code, response.json()["detail"]) == (504, "ocr_timeout")
    assert rows(test_db, "SELECT 1 FROM core.invoices") == []


# ---- isolation ----------------------------------------------------------------------


def test_bob_cannot_see_or_confirm_alices_invoice(clients, shop, test_db):
    alice, bob = clients(shop.alice), clients(shop.bob)
    invoice = upload(alice, shop.store_a).json()
    assert bob.get(f"/stores/{shop.store_a}/invoices").status_code == 404
    assert upload(bob, shop.store_a).status_code == 404
    assert bob.get(f"/stores/{shop.store_b}/invoices").json()["invoices"] == []
    # Alice's invoice and line ids through Bob's own store: not found.
    answer = decide(
        bob,
        shop.store_b,
        invoice,
        invoice["lines"][0],
        variant_id=str(shop.b_variant),
        unit_cost="1",
    )
    assert (answer.status_code, answer.json()["detail"]) == (404, "line_not_found")
    assert cost_rows(test_db) == []


def test_store_a_cannot_read_store_b_invoices_in_the_database(test_db, two_stores):
    with psycopg.connect(test_db.admin) as conn:
        for store in (two_stores.store_a, two_stores.store_b):
            invoice = conn.execute(
                "INSERT INTO core.invoices (store_id, file_name, status, reader)"
                " VALUES (%s, 'a.txt', 'read', 'fake') RETURNING id",
                (store,),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO core.invoice_lines (store_id, invoice_id, line_no, description,"
                " quantity, unit_cost, line_total) VALUES (%s, %s, 1, 'x', 1, 1, 1)",
                (store, invoice),
            )
    with app_connection(test_db, store_id=two_stores.store_a) as conn:
        for table in ("core.invoices", "core.invoice_lines"):
            assert conn.execute(f"SELECT store_id FROM {table}").fetchall() == [
                (two_stores.store_a,)
            ]
        with pytest.raises(InsufficientPrivilege):
            conn.execute(
                "INSERT INTO core.invoices (store_id, file_name, status, reader)"
                " VALUES (%s, 'a', 'read', 'fake')",
                (two_stores.store_b,),
            )


def test_the_database_refuses_an_unknown_cost_source(test_db, shop):
    with psycopg.connect(test_db.admin) as conn, pytest.raises(CheckViolation):
        conn.execute(
            "INSERT INTO core.variant_costs (store_id, variant_id, cost, source)"
            " VALUES (%s, %s, 1, %s)",
            (shop.store_a, shop.charger, f"guess-{uuid4()}"),
        )


# ---- the real reader ----------------------------------------------------------------


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract is not installed")
@pytest.mark.parametrize(("file_format", "content_type"), [("PNG", "image/png"), ("PDF", "pdf")])
def test_tesseract_reads_a_rendered_invoice(file_format, content_type):
    """English and digits only: enough to prove the pipeline, image and PDF.
    How well a real Hebrew invoice reads is NOT measured here. (This line is one that
    "heb+eng" misreads: its total came out as "0", see app/invoices/tesseract.py.)"""
    from PIL import Image, ImageDraw, ImageFont

    from app.invoices.parse import invoice_lines

    image = Image.new("RGB", (1200, 300), "white")
    font = ImageFont.load_default(size=48)
    ImageDraw.Draw(image).text((40, 100), "USB charger 10 40.00 400.00", fill="black", font=font)
    out = io.BytesIO()
    image.save(out, file_format)
    mime = "application/pdf" if content_type == "pdf" else content_type

    (line,) = invoice_lines(TesseractReader().read(out.getvalue(), mime))
    assert (line.quantity, line.unit_cost, line.line_total, line.needs_check) == (
        Decimal("10"),
        Decimal("40.00"),
        Decimal("400.00"),
        False,
    )
