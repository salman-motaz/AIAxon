"""FAKE invoice reader: no OCR at all. For tests and machines without Tesseract."""

from app.invoices.reader import ReadError, plain_text


class FakeInvoiceReader:
    """FAKE: a text/plain upload IS the text; images and PDFs are refused."""

    name = "fake"

    def read(self, data: bytes, content_type: str) -> str:
        if content_type != "text/plain":
            raise ReadError("fake reader can only read text files", "fake_reader_text_only")
        return plain_text(data)
