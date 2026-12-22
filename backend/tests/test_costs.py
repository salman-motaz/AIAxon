"""Purchase costs, the pure part (M-1.4): reading a typed cost, finding the cost on
a date, reading a costs CSV file. No database, network or clock: every expected
value is written by hand."""

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from app.costs.costs import (
    MAX_CSV_ROWS,
    CostError,
    CostPeriod,
    cost_on,
    cost_text,
    parse_cost,
    read_costs_csv,
)

# ---- parse_cost ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("85", Decimal("85")),
        ("85.5", Decimal("85.5")),
        ("85.50", Decimal("85.50")),
        ("  12.30 ", Decimal("12.30")),  # spaces around are ignored
        ("0", Decimal("0")),  # a free gift costs nothing: allowed
        ("12,50", Decimal("12.50")),  # a single comma is the decimal point (Excel, phones)
        ("٨٥٫٥٠", Decimal("85.50")),  # Arabic digits and decimal mark (phone keyboard)
        ("۸۵", Decimal("85")),  # Persian digits
        ("99999999999999.99", Decimal("99999999999999.99")),  # the biggest allowed
    ],
)
def test_a_valid_cost_is_read_exactly(typed, expected):
    cost = parse_cost(typed)
    assert cost == expected
    assert isinstance(cost, Decimal)


@pytest.mark.parametrize(
    ("typed", "code"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("abc", "invalid"),
        ("1,234.00", "invalid"),  # comma and point together: never guessed which is which
        ("1,2,3", "invalid"),
        ("1,234", "too_many_decimals"),  # read as 1.234, so refused, never a guess
        ("₪85", "invalid"),
        ("85.", "invalid"),
        (".5", "invalid"),
        ("1.2.3", "invalid"),
        ("1e3", "invalid"),
        ("NaN", "invalid"),
        ("-5", "negative"),
        ("-0.50", "negative"),
        ("12.345", "too_many_decimals"),
        ("100000000000000", "too_large"),  # 10**14 does not fit NUMERIC(18, 4)
    ],
)
def test_a_bad_cost_is_refused_with_a_code(typed, code):
    with pytest.raises(CostError) as error:
        parse_cost(typed)
    assert error.value.code == code


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        (Decimal("85.0000"), "85.00"),
        (Decimal("85.5000"), "85.50"),
        (Decimal("12.3456"), "12.3456"),  # never rounded
        (Decimal("12.3400"), "12.34"),
        (Decimal("0.0000"), "0.00"),
        (Decimal("100"), "100.00"),
    ],
)
def test_cost_text_keeps_every_digit_and_at_least_two_decimals(stored, shown):
    assert cost_text(stored) == shown


# ---- cost_on -------------------------------------------------------------------

JAN = datetime(2026, 1, 1, tzinfo=UTC)
MAR = datetime(2026, 3, 1, tzinfo=UTC)
HISTORY = [
    CostPeriod(Decimal("10"), None, JAN),  # the first cost: applies from the start
    CostPeriod(Decimal("12"), JAN, MAR),
    CostPeriod(Decimal("15"), MAR, None),  # the current cost
]


def test_the_first_cost_applies_to_sales_before_it_was_known():
    assert cost_on(datetime(2020, 5, 5, tzinfo=UTC), HISTORY) == Decimal("10")


def test_at_the_moment_of_change_the_new_cost_applies():
    assert cost_on(JAN, HISTORY) == Decimal("12")
    assert cost_on(MAR, HISTORY) == Decimal("15")


def test_just_before_the_change_the_old_cost_applies():
    assert cost_on(datetime(2026, 2, 28, 23, 59, 59, tzinfo=UTC), HISTORY) == Decimal("12")


def test_the_current_cost_applies_to_the_future():
    assert cost_on(datetime(2030, 1, 1, tzinfo=UTC), HISTORY) == Decimal("15")


def test_no_cost_is_never_guessed():
    assert cost_on(JAN, []) is None
    # A history that starts later (not possible from set_cost, but safe): no cost before it.
    assert cost_on(JAN, [CostPeriod(Decimal("15"), MAR, None)]) is None


def test_a_single_first_cost_covers_all_time():
    assert cost_on(JAN, [CostPeriod(Decimal("9.5"), None, None)]) == Decimal("9.5")


# ---- read_costs_csv ------------------------------------------------------------

A, B, C = uuid4(), uuid4(), uuid4()
VARIANTS = [(A, "UMB-1"), (B, "SHIRT-1"), (C, None)]


def csv(text: str, encoding: str = "utf-8") -> bytes:
    return text.encode(encoding)


def test_reads_the_template_columns_and_ignores_the_others():
    result = read_costs_csv(
        csv(f"variant_id,sku,product,variant,cost\n{A},UMB-1,מטריה,Default,85.50\n"), VARIANTS
    )
    assert result.errors == []
    assert result.costs == [(A, Decimal("85.50"))]
    assert result.skipped == 0


def test_excel_bom_and_semicolon_and_header_case_are_accepted():
    data = "﻿SKU ; Cost \nUMB-1;12\nSHIRT-1;7.5\n".encode()
    result = read_costs_csv(data, VARIANTS)
    assert result.errors == []
    assert result.costs == [(A, Decimal("12")), (B, Decimal("7.5"))]


def test_quoted_cells_with_commas_and_new_lines():
    data = csv(f'variant_id,product,cost\n{A},"Umbrella, big\nblack",3\n{B},Shirt,4\n')
    result = read_costs_csv(data, VARIANTS)
    assert result.errors == []
    assert result.costs == [(A, Decimal("3")), (B, Decimal("4"))]


def test_excel_hebrew_windows_csv_is_read():
    # Excel's plain "CSV" on Hebrew Windows is cp1255, not UTF-8: still read.
    data = "sku,product,cost\nUMB-1,מטריה,5\n".encode("cp1255")
    result = read_costs_csv(data, VARIANTS)
    assert result.errors == []
    assert result.costs == [(A, Decimal("5"))]


def test_neither_utf8_nor_cp1255_is_one_encoding_error():
    data = b"sku,cost\n\xff\x81,5\n"  # bytes that mean nothing in either encoding
    result = read_costs_csv(data, VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [(None, "encoding")]
    assert result.costs == []


def test_a_broken_csv_file_is_an_error_not_a_crash():
    data = ("sku,cost\n" + "x" * 200_000 + ",5\n").encode()  # one cell over csv's limit
    result = read_costs_csv(data, VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [(None, "invalid_file")]


@pytest.mark.parametrize(
    "header",
    ["", "sku,price\n", "variant_id,product\n", "product,cost\n"],
)
def test_a_header_without_cost_or_without_an_id_column_is_refused(header):
    result = read_costs_csv(csv(header + "UMB-1,5\n"), VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [(1, "header")]


def test_rows_without_a_cost_are_skipped_and_counted():
    data = csv(f"variant_id,sku,cost\n{A},UMB-1,\n{B},SHIRT-1,  \n{C},,1\n")
    result = read_costs_csv(data, VARIANTS)
    assert result.errors == []
    assert result.costs == [(C, Decimal("1"))]
    assert result.skipped == 2


def test_completely_empty_lines_are_ignored():
    # Excel often leaves rows like ",," at the end: not counted as skipped.
    result = read_costs_csv(csv("sku,cost\n\nUMB-1,5\n,\n"), VARIANTS)
    assert result.errors == []
    assert result.costs == [(A, Decimal("5"))]
    assert result.skipped == 0


def test_variant_id_wins_over_sku():
    # The id says shirt, the sku says umbrella: the id is the one we trust.
    result = read_costs_csv(csv(f"variant_id,sku,cost\n{B},UMB-1,5\n"), VARIANTS)
    assert result.costs == [(B, Decimal("5"))]


def test_sku_is_matched_exactly_after_trimming():
    result = read_costs_csv(csv("sku,cost\n  UMB-1 ,5\numb-1,6\n"), VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [(3, "not_found")]  # case matters


def test_the_apostrophe_added_by_our_template_is_removed_from_a_sku():
    variants = [(A, "-UMB")]  # our template writes it as '-UMB (formula guard)
    result = read_costs_csv(csv("sku,cost\n'-UMB,5\n"), variants)
    assert result.costs == [(A, Decimal("5"))]


def test_line_numbers_are_the_spreadsheet_rows():
    other_store_variant = uuid4()
    data = csv(
        "variant_id,sku,cost\n"  # line 1
        f"{A},,abc\n"  # line 2: bad cost
        ",NOPE,5\n"  # line 3: unknown sku
        f"{other_store_variant},,5\n"  # line 4: not a variant of this store
        "not-a-uuid,,5\n"  # line 5
        f"{B},,-1\n"  # line 6
        f"{C},,1.999\n"  # line 7
        f"{C},,2\n"  # line 8: fine
        f",,4\n"  # line 9: no id and no sku
    )
    result = read_costs_csv(data, VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [
        (2, "invalid"),
        (3, "not_found"),
        (4, "not_found"),
        (5, "not_found"),
        (6, "negative"),
        (7, "too_many_decimals"),
        (9, "not_found"),
    ]


def test_a_sku_shared_by_two_variants_is_ambiguous():
    variants = [(A, "SAME"), (B, "SAME")]
    result = read_costs_csv(csv("sku,cost\nSAME,5\n"), variants)
    assert [(e.line, e.code) for e in result.errors] == [(2, "sku_ambiguous")]


def test_the_same_variant_twice_is_a_duplicate():
    result = read_costs_csv(csv(f"variant_id,sku,cost\n{A},,5\n,UMB-1,6\n"), VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [(3, "duplicate")]


def test_too_many_rows_is_refused():
    rows = "".join(f",UMB-1,{n}\n" for n in range(MAX_CSV_ROWS + 1))
    result = read_costs_csv(csv("variant_id,sku,cost\n" + rows), VARIANTS)
    assert [(e.line, e.code) for e in result.errors] == [(None, "too_many_rows")]
    assert result.costs == []


def test_a_semicolon_file_with_decimal_commas_is_read():
    # Excel where "," is the decimal point saves "85,50" in a ";" file.
    result = read_costs_csv(b"sku;cost\nUMB-1;85,50\n", VARIANTS)
    assert result.errors == []
    assert result.costs == [(A, Decimal("85.50"))]
