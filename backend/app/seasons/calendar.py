"""When each season is, in Israel (S-3.1). Pure: the day is always passed in.

These are general dates, Claude's call, all editable here. The LLM only says which
season a product belongs to; when that season ends comes from this file.

winter, summer and back_to_school have the same dates every year. ramadan and the
holidays (Passover, and Rosh Hashana to the end of Sukkot) move, so they are a dated
table for FIRST_YEAR..LAST_YEAR. The dates are approximate (±1 day). A holiday window
starts 7 days before the holiday, when the shopping is.

Outside the table's years those two seasons are unknown: season_end_after answers None
(nothing to cap an order at) and in_season answers True (never "out of season", which
would order nothing). So after LAST_YEAR the season guard does not protect these two
seasons until the table is extended.
"""

from datetime import date, timedelta

SEASONS: tuple[str, ...] = (
    "winter",
    "summer",
    "ramadan",
    "holidays",
    "back_to_school",
    "all_year",
)

# season -> ((first month, day), (last month, day)). Both days are in the season.
FIXED = {
    "winter": ((11, 1), (3, 31)),  # crosses the new year
    "summer": ((5, 1), (9, 30)),
    "back_to_school": ((8, 1), (9, 15)),
}

FIRST_YEAR, LAST_YEAR = 2026, 2030

RAMADAN = [
    (date(2026, 2, 18), date(2026, 3, 19)),
    (date(2027, 2, 8), date(2027, 3, 9)),
    (date(2028, 1, 28), date(2028, 2, 26)),
    (date(2029, 1, 16), date(2029, 2, 14)),
    (date(2030, 1, 6), date(2030, 2, 4)),
    (date(2030, 12, 26), date(2031, 1, 24)),  # the second Ramadan that starts in 2030
]
# First day of Passover (7 days) and of Rosh Hashana.
PASSOVER = [
    date(2026, 4, 2),
    date(2027, 4, 22),
    date(2028, 4, 11),
    date(2029, 3, 31),
    date(2030, 4, 18),
]
ROSH_HASHANA = [
    date(2026, 9, 12),
    date(2027, 10, 2),
    date(2028, 9, 21),
    date(2029, 9, 10),
    date(2030, 9, 28),
]
BEFORE = timedelta(days=7)
DATED = {
    "ramadan": RAMADAN,
    "holidays": [(start - BEFORE, start + timedelta(days=6)) for start in PASSOVER]
    # Sukkot ends about 22 days after Rosh Hashana.
    + [(start - BEFORE, start + timedelta(days=22)) for start in ROSH_HASHANA],
}


def _window_around(season: str, day: date) -> tuple[date, date] | None:
    """The season's (first day, last day) that `day` is inside, or None."""
    if season in DATED:
        return next(((a, b) for a, b in DATED[season] if a <= day <= b), None)
    first, last = FIXED[season]
    for year in (day.year - 1, day.year):  # a winter may have started last year
        start = date(year, *first)
        end = date(year if last >= first else year + 1, *last)
        if start <= day <= end:
            return start, end
    return None


def _check(season: str) -> None:
    if season not in SEASONS:
        raise ValueError(f"unknown season: {season!r}")


def season_end_after(season: str, today: date) -> date | None:
    """The last day of the season `today` is inside; None outside it, for all_year,
    and where the dates are unknown."""
    _check(season)
    if season == "all_year":
        return None
    window = _window_around(season, today)
    return None if window is None else window[1]


def in_season(season: str, day: date) -> bool:
    _check(season)
    if season == "all_year" or _window_around(season, day) is not None:
        return True
    return season in DATED and not FIRST_YEAR <= day.year <= LAST_YEAR
