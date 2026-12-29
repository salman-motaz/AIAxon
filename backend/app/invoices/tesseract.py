"""Reading invoices with Tesseract (free OCR, Hebrew + English), on our own machine.

Images are opened with Pillow; a PDF's first pages are first turned into images by
pdf2image (poppler). Uploads are untrusted: only PNG and JPEG are decoded (Pillow knows
many more formats, which we never need), pictures and PDF pages with too many pixels are
refused before they are decoded, and the whole read has one time limit. Reading
Hebrew is not exact, which is why nothing is saved before the owner confirms it.
"""

import io
import math
import re
import time

from app.invoices.reader import READ_DEADLINE_SECONDS, ReadError, plain_text

# Both languages, English FIRST. Measured on rendered test lines (not real invoices):
# with "heb+eng" most English lines got their last number read as "0" (30 of 108 right),
# with "eng+heb" all 108 were right, and Hebrew lines read equally well (53 vs 52 of 54).
LANGUAGES = "eng+heb"
MAX_PDF_PAGES = 3
MAX_PIXELS = 20_000_000  # an A4 page at 300 dpi is about 9 million
PDF_DPI = 200
# --psm 6: read the page as one block of text, so a table row stays one line.
CONFIG = "--psm 6"


TOO_LARGE = "image_too_large"


def time_left(deadline: float) -> int:
    """Whole seconds left for the next external program (0 would mean "no limit")."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise ReadError("reading took too long", "ocr_timeout")
    return math.ceil(left)


def check_pdf_page_sizes(data: bytes, deadline: float) -> None:
    """Refuse a page that would become a huge picture, BEFORE poppler draws it."""
    from pdf2image import pdfinfo_from_bytes

    info = pdfinfo_from_bytes(
        data, first_page=1, last_page=MAX_PDF_PAGES, timeout=time_left(deadline)
    )
    for key, value in info.items():
        if re.fullmatch(r"Page\s+\d+\s+size", key):  # "595.2 x 841.9 pts (A4)"
            width, height = (float(side) for side in str(value).split()[:3:2])
            if width * height * (PDF_DPI / 72) ** 2 > MAX_PIXELS:
                raise ReadError("a page is too large", TOO_LARGE)


class TesseractReader:
    name = "tesseract"

    def read(self, data: bytes, content_type: str) -> str:
        if content_type == "text/plain":
            return plain_text(data)
        # Imported here: the app starts (with the FAKE reader) without them.
        import pytesseract
        from PIL import Image

        Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own guard against "bombs"
        deadline = time.monotonic() + READ_DEADLINE_SECONDS
        try:
            if content_type == "application/pdf":
                from pdf2image import convert_from_bytes

                check_pdf_page_sizes(data, deadline)
                pages = convert_from_bytes(
                    data,
                    dpi=PDF_DPI,
                    first_page=1,
                    last_page=MAX_PDF_PAGES,
                    timeout=time_left(deadline),
                )
            else:
                image = Image.open(io.BytesIO(data), formats=["PNG", "JPEG"])
                if image.width * image.height > MAX_PIXELS:  # known before decoding
                    raise ReadError("the picture is too large", TOO_LARGE)
                pages = [image]
            return "\n".join(
                pytesseract.image_to_string(
                    page, lang=LANGUAGES, config=CONFIG, timeout=time_left(deadline)
                )
                for page in pages
            )
        except ReadError:
            raise
        except Image.DecompressionBombError:
            raise ReadError("the picture is too large", TOO_LARGE) from None
        except Exception as error:  # a broken file fails in many different ways
            time_left(deadline)  # a program stopped at the deadline: say so
            # Only the kind of error: the message could quote the invoice.
            raise ReadError(f"could not read the file ({type(error).__name__})") from None
