"""The invoice reader interface: a file in, its text out.

OCR is a platform like Shopify or the LLM, so it stays behind this interface (intent
§14). Two readers: TesseractReader (app/invoices/tesseract.py, free, runs on our own
machine: the invoice is never sent anywhere) and FakeInvoiceReader (FAKE, fake.py).
read() is synchronous and slow; the API runs it in a thread (asyncio.to_thread).
"""

import importlib.util
import shutil
from typing import Protocol

from app.config import Settings

# One limit for a whole upload, all pages and programs together.
READ_DEADLINE_SECONDS = 60


class ReadError(Exception):
    """The file could not be read. `code` is shown to the owner (i18n)."""

    def __init__(self, message: str, code: str = "unreadable") -> None:
        super().__init__(message)
        self.code = code


class InvoiceReader(Protocol):
    name: str  # saved with the invoice: 'tesseract' or 'fake'

    def read(self, data: bytes, content_type: str) -> str: ...


def plain_text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ReadError("the text file is not UTF-8", "encoding") from None


def tesseract_installed() -> bool:
    return (
        importlib.util.find_spec("pytesseract") is not None
        and shutil.which("tesseract") is not None
    )


def get_invoice_reader(settings: Settings) -> InvoiceReader:
    """INVOICE_READER=tesseract|fake. Empty: Tesseract if it is installed, else FAKE."""
    from app.invoices.fake import FakeInvoiceReader
    from app.invoices.tesseract import TesseractReader

    name = settings.invoice_reader or ("tesseract" if tesseract_installed() else "fake")
    return TesseractReader() if name == "tesseract" else FakeInvoiceReader()
