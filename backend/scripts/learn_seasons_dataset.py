"""Each store's own seasons (S-5.2, type 5) on the public Online Retail II dataset.

Run: make dataset (once), then make seasons-dataset. Writes ml/results/store_seasons.md.
Reading the spreadsheet takes a few minutes.

PUBLIC DATASET (Online Retail II, UCI, CC BY 4.0: one UK online gift shop), for
development only, never shown as a real store (intent §9.1).

Steps:
1. Clean the dataset into sale lines (scripts/online_retail.py).
2. Per product (its first 5 stock-code digits) and day: units sold. A usable day is a
   day the shop sold anything at all (the dataset has no stock levels; a day with no
   sale in the whole shop was a closed day).
3. The 200 best-selling products (units in the 24 months used), each through the same
   pure code as a real store: app/seasons/learn.py (month_units -> learn_season), with
   "today" the day after the data's last complete day.
"""

import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from app.seasons.learn import (
    MIN_MONTHS,
    MIN_USABLE_DAYS,
    SEASON_INDEX,
    WINDOW_MONTHS,
    LearnedSeason,
    add_months,
    learn_season,
    month_units,
    usable_for_guard,
)
from scripts.online_retail import CleanData, Row, clean, product_id, read_rows

DATA = Path("/ml/data/online_retail_ii/online_retail_II.xlsx")
RESULTS = Path("/ml/results/store_seasons.md")
TOP = 200
EXAMPLES = 10
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
UPLIFT_BUCKETS = ((Decimal("1.5"), "1.50–1.99"), (Decimal(2), "2.00–2.99"),
                  (Decimal(3), "3.00–4.99"), (Decimal(5), "5.00 and more"))  # fmt: skip


@dataclass(frozen=True)
class Result:
    code: str  # the product's 5-digit stock code
    name: str  # the dataset's description (a public product name)
    units: int  # units sold in the months used
    season: LearnedSeason | None


def product_days(
    data: CleanData, first: date, until: date
) -> tuple[dict[UUID, dict[date, int]], set[date]]:
    """(product -> day -> units, the days the shop sold anything), first <= day < until."""
    product_of = {v.variant_id: v.product_id for v in data.variants}
    units: dict[UUID, dict[date, int]] = defaultdict(lambda: defaultdict(int))
    open_days: set[date] = set()
    for sale in data.sales:
        if first <= sale.day < until:
            units[product_of[sale.variant_id]][sale.day] += sale.quantity
            open_days.add(sale.day)
    return units, open_days


def learn_top(
    units: dict[UUID, dict[date, int]],
    open_days: set[date],
    today: date,
    names: dict[UUID, tuple[str, str]],
    top: int = TOP,
) -> list[Result]:
    """learn_season for the `top` best-selling products, best seller first."""
    best = sorted(units, key=lambda p: (-sum(units[p].values()), names.get(p, ("", ""))[0]))
    results = []
    for product in best[:top]:
        sold = units[product]
        days = [(day, sold.get(day, 0), True) for day in sorted(open_days)]
        code, name = names.get(product, ("?", "?"))
        season = learn_season(month_units(days, today))
        results.append(Result(code, name, sum(sold.values()), season))
    return results


def months_text(season: LearnedSeason) -> str:
    start, end = MONTHS[season.start_month - 1], MONTHS[season.end_month - 1]
    return start if start == end else f"{start}–{end}"


def bucket_of(uplift: Decimal) -> str:
    return [label for low, label in UPLIFT_BUCKETS if uplift >= low][-1]


def counts_table(header: str, counts: Counter, keys: Iterable[str]) -> str:
    rows = [f"| {header} | Products |", "|---|---:|"]
    rows += [f"| {key} | {counts[key]} |" for key in keys if counts[key]]
    return "\n".join(rows)


def report(results: list[Result], first: date, last: date, today: date, minutes: float) -> str:
    """The markdown of ml/results/store_seasons.md. Pure, for the tests."""
    found = [r for r in results if r.season is not None]
    seasons = [r.season for r in found if r.season is not None]
    length = Counter(len_of(s) for s in seasons)
    uplifts = sorted(s.uplift for s in seasons)
    examples = "\n".join(
        f"| {r.code} | {r.name} | {r.units:,} | {months_text(r.season)} | ×{r.season.uplift} "
        f"| {r.season.months_of_history} |"
        for r in found[:EXAMPLES]
        if r.season is not None
    )
    median = uplifts[len(uplifts) // 2] if uplifts else None
    starts = Counter(MONTHS[s.start_month - 1] for s in seasons)
    ends = Counter(MONTHS[s.end_month - 1] for s in seasons)
    lengths = Counter({str(k): v for k, v in length.items()})
    buckets = Counter(bucket_of(u) for u in uplifts)
    return REPORT.format(
        generated=datetime.now().strftime("%Y-%m-%d"),
        minutes=minutes,
        first=first,
        last=last,
        today=today,
        top=len(results),
        window=WINDOW_MONTHS,
        min_months=MIN_MONTHS,
        min_days=MIN_USABLE_DAYS,
        index=float(SEASON_INDEX),
        learned=len(found),
        share=len(found) / len(results) if results else 0,
        none=len(results) - len(found),
        guard=sum(1 for s in seasons if usable_for_guard(s)),
        single=sum(1 for s in seasons if not usable_for_guard(s)),
        starts=counts_table("Start month", starts, MONTHS),
        ends=counts_table("End month", ends, MONTHS),
        lengths=counts_table("Months in the season", lengths, [str(n) for n in range(1, 12)]),
        uplifts=counts_table("Uplift", buckets, [label for _, label in UPLIFT_BUCKETS]),
        lowest=uplifts[0] if uplifts else "—",
        median=median if median is not None else "—",
        highest=uplifts[-1] if uplifts else "—",
        examples=examples or "| — | | | | | |",
    )


def len_of(season: LearnedSeason) -> int:
    return (season.end_month - season.start_month) % 12 + 1


def with_names(rows: Iterable[Row], names: dict[UUID, tuple[str, str]]) -> Iterator[Row]:
    """Passes the rows on, keeping each product's first description (a product name)."""
    for row in rows:
        code = str(row[1])
        if code[:5].isdigit():
            names.setdefault(product_id(code), (code[:5], str(row[2] or "").strip()))
        yield row


def main() -> None:
    if not DATA.exists():
        sys.exit(f"{DATA} is missing. Run: make dataset")
    began = time.monotonic()
    print("Reading the dataset (a few minutes)...", flush=True)
    names: dict[UUID, tuple[str, str]] = {}
    data = clean(with_names(read_rows(str(DATA)), names))
    # The data stops at midday on its last day: that day is not complete.
    last = max(s.day for s in data.sales) - timedelta(days=1)
    today = last + timedelta(days=1)
    first = add_months(today.replace(day=1), -WINDOW_MONTHS)
    units, open_days = product_days(data, first, today.replace(day=1))
    results = learn_top(units, open_days, today, names)
    text = report(results, first, last, today, (time.monotonic() - began) / 60)
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(text)
    print(text)
    print(f"\nWritten to ml/results/{RESULTS.name}")


REPORT = """# Each store's own seasons on a public dataset (S-5.2, type 5)

> **Public dataset (Online Retail II, UCI, CC BY 4.0: one UK online gift shop), for
> development only. Not a real store, and never shown as one (intent §9.1).**

Generated by `make seasons-dataset` on {generated} (took {minutes:.0f} min). Do not edit by hand.

**What ran:** the same pure code as a real store's nightly job, `backend/app/seasons/learn.py`
(`month_units` -> `learn_season`), on the {top} best-selling products (units in the months used).

**Settings:**
- Data: {first} to {last} (the last day is cut: the data stops at midday). "Today" = {today}.
- Months: the last {window} full months before today's month. A usable day = a day the shop
  sold anything (the dataset has no stock levels). A month = units on usable days / usable
  days × days in the month; fewer than {min_days} usable days -> missing. At least
  {min_months} months needed.
- Seasonal index = calendar-month mean / mean of the calendar-month means. The season = the
  run of months (wrapping Dec -> Jan) with index >= {index} around the highest month.
  Uplift = the mean index of the season's months.

## Result

**{learned} of {top} products ({share:.0%}) have a learned season**; {none} have none (no
month at least {index} × an ordinary month, or too little history).

**{guard} of them pass `usable_for_guard`** (a run of at least 2 months): only these may
change a reorder, and only for a product whose owner confirmed a seasonal code (not
all_year). The other {single} are one-month "seasons" (lumpy wholesale orders, most
likely noise): shown on the Seasons screen as "probably noise", never used by the guard.

Uplift of the products with a season: lowest ×{lowest}, median ×{median}, highest ×{highest}.

{uplifts}

{starts}

{ends}

{lengths}

## 10 examples (best sellers with a season)

| Code | Product (dataset description) | Units | Season | Uplift | Months |
|---|---|---:|---|---:|---:|
{examples}

*Units*: sold in the months used. *Months*: months of history that were not missing.
"""


if __name__ == "__main__":
    main()
