"""Reading invoice lines and proposing a product (S-4.2): pure, no database.

Hand numbers (the plan's):
  "מטען USB-C 10 40.00 400.00" -> 10 x 40.00 = 400.00: ok.
  "כיסוי 5 20.00 90.00"        -> 5 x 20.00 = 100.00, the line says 90.00: needs_check.
  3 x 33.33 = 99.99, the line says 100.00: off by 0.01, still ok; 100.02 is not.
"""

import time
from decimal import Decimal
from uuid import uuid4

import pytest

from app.invoices.match import Matcher, VariantName, match_variant
from app.invoices.parse import ParsedLine, invoice_lines


def line(description, quantity, unit_cost, line_total, needs_check=False):
    return ParsedLine(
        description, Decimal(quantity), Decimal(unit_cost), Decimal(line_total), needs_check
    )


def test_the_plan_lines():
    text = "מטען USB-C 10 40.00 400.00\nכיסוי 5 20.00 90.00\n"
    assert invoice_lines(text) == [
        line("מטען USB-C", "10", "40.00", "400.00"),
        line("כיסוי", "5", "20.00", "90.00", needs_check=True),
    ]


def test_one_agora_of_rounding_is_accepted_two_are_not():
    assert invoice_lines("A 3 33.33 100.00")[0].needs_check is False
    assert invoice_lines("A 3 33.33 100.02")[0].needs_check is True


def test_right_to_left_output_puts_the_numbers_first():
    # OCR of a Hebrew page may give the columns in visual order: total, unit, quantity.
    assert invoice_lines("400.00 40.00 10 מטען USB-C") == [
        line("מטען USB-C", "10", "40.00", "400.00")
    ]


def test_marks_currency_signs_separators_and_direction_characters():
    text = (
        "\u200fמטען\u200e 100 ₪12.50 1,250.00 ₪\n"
        "| כבל | 2 | 15,50 | 31.00 |\n"
        'נרתיק 4 10.00 ש"ח 40.00 ש"ח'
    )
    assert invoice_lines(text) == [
        line("מטען", "100", "12.50", "1250.00"),
        line("כבל", "2", "15.50", "31.00"),
        line("נרתיק", "4", "10.00", "40.00"),
    ]


def test_numbers_inside_the_description_stay_there():
    assert invoice_lines("כיסוי לאייפון 14 10 40.00 400.00") == [
        line("כיסוי לאייפון 14", "10", "40.00", "400.00")
    ]


@pytest.mark.parametrize(
    "text",
    [
        "",
        "חשבונית מס 2041",
        "תאריך 29/12/2026",
        "טלפון 03-5551234",
        'סה"כ 2 245.00 490.00',  # a totals line, not a product
        'מע"מ 18 100.00 18.00',
        "Total 1 2 3",
        "מטען 0 40.00 0.00",  # nothing was bought
        "מטען 10 40.00",  # only two numbers: no line total to check against
        "10 40.00 400.00",  # no description
        "מטען 10 99999999999999999.00 1.00",  # too large for the database
    ],
)
def test_lines_that_are_not_invoice_lines(text):
    assert invoice_lines(text) == []


def test_at_most_200_lines_and_long_descriptions_are_cut():
    lines = invoice_lines(("A" * 900 + " 1 2.00 2.00\n") * 300)
    assert len(lines) == 200
    assert len(lines[0].description) == 300


def test_200_lines_against_5000_variants_is_quick():
    """Review I2: the SKU and title lookup must not grow into seconds."""
    variants = [
        VariantName(uuid4(), f"כיסוי לטלפון דגם {i}", "Default Title", f"SKU-{i}")
        for i in range(5000)
    ]
    text = "".join(f"כיסוי לטלפון SKU-{i} 2 10.00 20.00\n" for i in range(200))
    started = time.perf_counter()
    matcher = Matcher(variants)
    proposed = [matcher.match(line.description) for line in invoice_lines(text)]
    assert time.perf_counter() - started < 2
    assert proposed == [v.variant_id for v in variants[:200]]


# ---- which product is this line about? ----------------------------------------------

CHARGER, CASE_S, CASE_L = uuid4(), uuid4(), uuid4()
VARIANTS = [
    VariantName(CHARGER, "מטען מהיר USB-C", "Default Title", "CHG-20"),
    VariantName(CASE_S, "כיסוי סיליקון", "קטן", "CASE-S"),
    VariantName(CASE_L, "כיסוי סיליקון", "גדול", "CASE-L"),
]


def test_an_exact_sku_wins_over_the_title():
    assert match_variant("מטען מהיר USB-C (case-l)", VARIANTS) == CASE_L


def test_a_sku_inside_another_code_does_not_match():
    assert match_variant("CHG-200 adaptor", VARIANTS) is None


def test_title_words_at_least_half():
    # "מטען מהיר USB-C" = מטען, מהיר, usb, c (4 words). 2 of 4 found = 50%: enough.
    assert match_variant("מטען מהיר לרכב", VARIANTS) == CHARGER
    assert match_variant("מטען לרכב", VARIANTS) is None  # 1 of 4


def test_two_sizes_that_match_equally_propose_nothing():
    assert match_variant("כיסוי סיליקון", VARIANTS) is None
    assert match_variant("כיסוי סיליקון גדול", VARIANTS) == CASE_L


def test_a_sku_shared_by_two_variants_is_not_a_match():
    twins = [VariantName(uuid4(), "A", "x", "DUP"), VariantName(uuid4(), "B", "y", "DUP")]
    assert match_variant("thing DUP", twins) is None


def test_a_sku_with_spaces_or_slashes_is_found():
    odd = [VariantName(uuid4(), "A", "x", "AB 12/7"), VariantName(uuid4(), "B", "y", "AB")]
    assert match_variant("thing (ab 12/7)", odd[:1]) == odd[0].variant_id
    assert match_variant("thing AB-1", odd) is None
