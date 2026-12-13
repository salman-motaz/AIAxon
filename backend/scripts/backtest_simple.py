"""Backtest of the simple forecasting methods on Online Retail II (S-2.2).

Run: make dataset (once), then make backtest. Writes ml/results/simple_methods.md.

Steps:
1. Clean the dataset into sale lines (scripts/online_retail.py).
2. Build daily sales per product with the S-2.1 code, so closed days and
   likely stock-outs are marked exactly as for a real store.
3. Cut the last 12 x 28 days (almost a year) into windows. For each window,
   build the history again as it was on the day before the window (the
   stock-out rule looks at whether sales came back; with the full data it
   would see the future), forecast 28 days, compare with what sold.

Scored: products that sold at least once before the window. Products that
first sell inside a window have no history for any method; their share of
sales is reported instead.
"""

import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from app.forecast.backtest import Score, score_window, window_starts
from app.forecast.simple import HORIZON_DAYS, History, average_28, last_season
from app.sales.daily import build_daily_sales
from scripts.online_retail import CleanData, clean, read_rows

DATA = Path("/ml/data/online_retail_ii/online_retail_II.xlsx")
RESULTS = Path("/ml/results/simple_methods.md")
WINDOWS = 12
CHUNK = 1000  # products per build_daily_sales call, to keep memory low
METHODS = {"28-day average": average_28, "Last season": last_season}


class Daily:
    """Each product's days from its first sale: units sold and whether demand was real."""

    def __init__(self, data: CleanData, first_day: date, last_day: date):
        self.first_day = first_day
        self.start: dict[str, date] = {}
        self.units: dict[str, list[int]] = {}
        self.usable: dict[str, list[bool]] = {}
        self.closed_days: set[date] = set()
        self.likely_out = 0
        variants = [v for v in data.variants if v.first_day <= last_day]
        for n in range(0, len(variants), CHUNK):
            chunk = variants[n : n + CHUNK]
            rows = build_daily_sales(chunk, data.sales, data.returns, {}, first_day, last_day)
            for row in rows:
                key = str(row.variant_id)
                if key not in self.start:
                    self.start[key], self.units[key], self.usable[key] = row.day, [], []
                real = not row.store_closed and row.stock_status != "likely_out"
                self.units[key].append(row.units_sold)
                self.usable[key].append(real)
                self.likely_out += row.stock_status == "likely_out"
                if row.store_closed:
                    self.closed_days.add(row.day)

    def days(self, key: str, start: date, end: date) -> History:
        """The product's days from start to end (both included)."""
        offset = (self.start[key] - start).days  # >0: the product started later
        a, b = max(0, -offset), (end - self.start[key]).days + 1
        return History(units=self.units[key][a:b], usable=self.usable[key][a:b])


def pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1%}"


def main() -> None:
    if not DATA.exists():
        sys.exit(f"{DATA} is missing. Run: make dataset")
    began = time.monotonic()
    print("Reading the dataset...", flush=True)
    data = clean(read_rows(str(DATA)))
    first_day = min(s.day for s in data.sales)
    # The data stops at midday on its last day: that day is not complete.
    last_day = max(s.day for s in data.sales) - timedelta(days=1)
    print(f"{len(data.sales):,} sale lines, {len(data.variants):,} products", flush=True)

    full = Daily(data, first_day, last_day)  # what really sold, for scoring
    totals = {name: Score() for name in METHODS}
    lines = []
    for start in window_starts(last_day, WINDOWS):
        end = start + timedelta(days=HORIZON_DAYS - 1)
        past = Daily(data, first_day, start - timedelta(days=1))  # as known the day before
        histories = {
            key: past.days(key, past.start[key], start - timedelta(1)) for key in past.start
        }
        actuals = {key: full.days(key, start, end) for key in histories}
        scores = score_window(histories, actuals, METHODS)
        new_units = sum(
            sum(u for u, ok in zip(h.units, h.usable, strict=True) if ok)
            for key in full.start
            if key not in histories and full.start[key] <= end
            for h in [full.days(key, start, end)]
        )
        scored = scores["28-day average"].actual
        for name, score in scores.items():
            totals[name].add(score)
        avg, season = scores["28-day average"], scores["Last season"]
        lines.append(
            f"| {start:%d %b %Y} – {end:%d %b %Y} | {avg.products:,} | {scored:,} "
            f"| {pct(avg.wape_daily)} | {pct(avg.wape_total)} "
            f"| {pct(season.wape_daily)} | {pct(season.wape_total)} "
            f"| {season.fallbacks / season.products:.0%} "
            f"| {pct(new_units / (scored + new_units) if scored + new_units else None)} |"
        )
        print(lines[-1], flush=True)

    avg, season = totals["28-day average"], totals["Last season"]
    lines.append(
        f"| **All {WINDOWS} windows** | {avg.products:,} | {avg.actual:,} "
        f"| **{pct(avg.wape_daily)}** | **{pct(avg.wape_total)}** "
        f"| **{pct(season.wape_daily)}** | **{pct(season.wape_total)}** "
        f"| {season.fallbacks / season.products:.0%} | |"
    )
    product_days = sum(len(units) for units in full.units.values())
    report = REPORT.format(
        generated=datetime.now().strftime("%Y-%m-%d"),
        first=first_day,
        last=last_day,
        sales=len(data.sales),
        products=len(data.variants),
        cancelled=data.cancelled_sales,
        returns=len(data.returns),
        closed=len(full.closed_days),
        likely_out=full.likely_out,
        likely_share=full.likely_out / product_days,
        rows="\n".join(lines),
        minutes=(time.monotonic() - began) / 60,
    )
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(report)
    print(f"\nWritten to ml/results/{RESULTS.name}")


REPORT = """# Simple methods — backtest results (S-2.2)

Generated by `make backtest` on {generated} (took {minutes:.0f} min). Do not edit by hand.

**Data:** Online Retail II (UCI, CC BY 4.0), one UK online gift shop, {first} to {last}.
For development and measurement only, never shown as a real store (intent §9.1).
After cleaning (`backend/scripts/online_retail.py`): {sales:,} sale lines, {products:,} products;
{cancelled:,} sale lines dropped as cancelled in full, {returns:,} returns.

**Daily sales** built with the S-2.1 code: {closed} closed days found (Saturdays, the Christmas
breaks), {likely_out:,} product-days marked `likely_out` ({likely_share:.2%} of all product-days).
These days are not scored and not used in the 28-day average.

**Split:** the last 12 × 28 days, each window forecast only from the days before it.
**Horizon:** 28 days. **Metric:** WAPE = Σ|sold − forecast| / Σ sold, lower is better.
- *Daily*: error day by day (does the method know which day it sells?).
- *4-week*: error in each product's 28-day total (what matters for how much to order).

Forecasting 0 for everything gives a daily WAPE of exactly 100%: a method is
only useful where it scores below that.

| Window | Products | Units | Avg daily | Avg 4-wk | Season daily | Season 4-wk | No season | New |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
{rows}

- *Avg*: the 28-day average. *Season*: last season (same days 52 weeks earlier).
- *4-wk*: the 4-week view above.
- *Products*: products that sold at least once before the window (they have a history).
- *Units*: units sold by those products on the scored days.
- *No season*: products younger than 52 weeks, forecast with the 28-day average instead.
- *New*: share of the window's units sold by products with no history; not scored.
"""


if __name__ == "__main__":
    main()
