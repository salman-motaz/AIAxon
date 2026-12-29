"""scripts/scenario_report.py: the table builder (pass / fail / linked, a crash is a
fail, a linked test that no longer exists is a fail) and the real scenarios all pass."""

from pathlib import Path

import pytest

from scripts.scenario_report import (
    LINKED,
    SCENARIOS,
    TESTS,
    Linked,
    Row,
    Scenario,
    build_rows,
    has_test,
    report,
    table,
)


def ok():
    return "84", True


def wrong():
    return "81", False


def crash():
    raise ValueError("cost must not be negative")


def test_pass_fail_and_a_crash_is_a_fail(tmp_path):
    rows = build_rows(
        [
            Scenario("a", "§10", "84", ok),
            Scenario("b", "§10", "84", wrong),
            Scenario("c", "§10", "84", crash),
        ],  # fmt: skip
        [],
        tmp_path,
    )
    assert [r.status for r in rows] == ["pass", "fail", "fail"]
    assert rows[1].actual == "81"
    assert rows[2].actual == "error: ValueError: cost must not be negative"


def test_a_linked_test_must_exist(tmp_path: Path):
    (tmp_path / "test_x.py").write_text("async def test_undo(db):\n    pass\n")
    found = Linked("undo", "§10", "exact", ("tests/test_x.py::test_undo",))
    gone = Linked("undo", "§10", "exact", ("tests/test_x.py::test_renamed",))
    no_file = Linked("undo", "§10", "exact", ("tests/test_y.py::test_undo",))
    rows = build_rows([], [found, gone, no_file], tmp_path)
    assert [r.status for r in rows] == ["linked", "fail", "fail"]
    assert rows[0].actual == "covered by pytest `tests/test_x.py::test_undo`, run in CI"
    assert rows[1].actual == "test not found: tests/test_x.py::test_renamed"


def test_has_test_matches_whole_names_only(tmp_path: Path):
    (tmp_path / "test_x.py").write_text("def test_undo_twice():\n    pass\n")
    assert has_test("tests/test_x.py::test_undo_twice", tmp_path)
    assert not has_test("tests/test_x.py::test_undo", tmp_path)  # a prefix is not the test


def test_the_table_escapes_pipes_and_counts_each_status():
    rows = [
        Row("a | b", "§10", "x", "y\nz", "pass"),
        Row("c", "§3", "x", "w", "fail"),
        Row("d", "§10", "x", "v", "linked"),
    ]
    assert "| a \\| b | §10 | x | y z | pass |" in table(rows)
    text = report(rows, "2026-12-29")
    assert "**1 pass, 1 fail, 1 linked.**" in text
    assert "does not run them" in text


def test_every_real_scenario_passes():
    rows = build_rows(SCENARIOS, [], TESTS)
    assert [(r.name, r.actual) for r in rows if r.status != "pass"] == []


@pytest.mark.parametrize("link", LINKED, ids=lambda link: link.name)
def test_every_linked_test_exists(link):
    for test_id in link.tests:
        assert has_test(test_id, TESTS), test_id
