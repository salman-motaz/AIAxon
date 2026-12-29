"""The general season windows (S-3.1): pure, hand-checked dates."""

from datetime import date

import pytest
from app.seasons.calendar import SEASONS, in_season, season_end_after


def test_the_season_codes():
    assert SEASONS == ("winter", "summer", "ramadan", "holidays", "back_to_school", "all_year")


@pytest.mark.parametrize(
    ("season", "day", "end"),
    [
        # Values from the plan (Task 3.1).
        ("winter", date(2027, 3, 20), date(2027, 3, 31)),
        ("winter", date(2027, 7, 1), None),
        ("winter", date(2026, 12, 29), date(2027, 3, 31)),  # the window crosses the new year
        ("summer", date(2027, 9, 20), date(2027, 9, 30)),
        ("all_year", date(2027, 1, 1), None),
        # Edges: both ends of a window are inside it.
        ("winter", date(2026, 11, 1), date(2027, 3, 31)),
        ("winter", date(2027, 3, 31), date(2027, 3, 31)),
        ("back_to_school", date(2027, 8, 1), date(2027, 9, 15)),
        ("back_to_school", date(2027, 9, 16), None),
        # Ramadan 2027: 02-08 .. 03-09 (approximate).
        ("ramadan", date(2027, 2, 8), date(2027, 3, 9)),
        ("ramadan", date(2027, 3, 10), None),
        # Passover 2027 starts 04-22: from 04-15 (7 days before) to 04-28 (7 days long).
        ("holidays", date(2027, 4, 15), date(2027, 4, 28)),
        ("holidays", date(2027, 4, 14), None),
        # Rosh Hashana 2027 is 10-02: from 09-25 to 10-02 + 22 days = 10-24.
        ("holidays", date(2027, 9, 25), date(2027, 10, 24)),
        ("holidays", date(2027, 10, 25), None),
    ],
)
def test_season_end_after(season, day, end):
    assert season_end_after(season, day) == end


def test_in_season():
    assert in_season("all_year", date(2027, 7, 1))
    assert in_season("winter", date(2027, 1, 15))
    assert not in_season("winter", date(2027, 4, 1))
    assert not in_season("summer", date(2027, 4, 30))
    assert in_season("ramadan", date(2028, 2, 26))
    assert not in_season("ramadan", date(2028, 2, 27))


@pytest.mark.parametrize("season", ["ramadan", "holidays"])
def test_outside_the_dated_table_the_season_is_unknown(season):
    # No dates for 2035: no end to cap at, and never "out of season" (that would order 0).
    day = date(2035, 6, 1)
    assert season_end_after(season, day) is None
    assert in_season(season, day)


def test_an_unknown_code_is_refused():
    with pytest.raises(ValueError):
        season_end_after("spring", date(2027, 1, 1))
    with pytest.raises(ValueError):
        in_season("spring", date(2027, 1, 1))
