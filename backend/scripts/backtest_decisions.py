"""Backtest of the reorder decisions on Online Retail II (S-5.3, intent §9).

Run: make dataset (once), then make backtest-decisions. Writes
ml/results/backtest_decisions.md. Reading the spreadsheet takes a few minutes.

PUBLIC DATASET (Online Retail II, UCI, CC BY 4.0: one UK online wholesale gift shop),
for development only, never shown as a real store (intent §9.1). It has NO stock
levels, so the stock is imagined: this is a simulation of the ORDER RULE, not of an
owner's outcomes.

What it measures: if the shop had held 7 days of stock at each origin and had ordered
what a policy says, would the stock plus the order have covered the next 21 days?

Steps:
1. Clean the dataset into sale lines (scripts/online_retail.py) and build each
   variant's daily sales with the S-2.1 code (scripts/backtest_simple.py's Daily:
   closed days and likely stock-outs are marked exactly as for a real store).
2. Origins: the last ORIGINS four-week window starts (app/forecast/backtest.py).
   At each origin the history is built again from the days before it only (the
   stock-out marks would otherwise see the future). One known look-ahead stays (final
   review I-4): clean() matches cancellations once on the whole dataset, so a sale
   before the origin cancelled up to 30 days after it is already gone. clean() is not
   changed (the S-2.2/S-2.3 results depend on it); the report says so.
3. Per variant with at least MIN_HISTORY_DAYS of history at the origin:
     rate  = the 28-day average (app/forecast/simple.py, usable days only); this is
             what the reorder decisions use (USE_MODEL is False: the demand model did
             not beat it, ml/results/model.md)
     stock = 7 × rate, rounded half up to whole units (imagined)
   Four policies, all with lead time 7 and cover 14 (21 days):
     naive           ceil(21 × rate) − stock
     plan            app/reorder/decisions.reorder_input -> app/reorder/plan.reorder_plan,
                     the season confirmed as all_year (no season guard; the falling-trend
                     guard still works)
     plan + calendar the same, the product confirmed with the calendar season that
                     matches its learned months (calendar_code_for); no learned season
     plan + learned  plan + calendar, and the store's own learned season
                     (app/seasons/learn.py, learned from the 24 full months before the
                     origin's month only, only seasons that pass usable_for_guard) may
                     shorten the season end: app/reorder/decisions.season_with_learned,
                     the same function the app uses (final ruling: it only makes an
                     order smaller, never blocks by itself)
   A product with no usable learned season: all three plan policies are "plan".
   A variant with rate 0 (no sale on the usable days of the last 28) gets no order from
   any policy (unknown rate, intent §7): counted, not scored.
4. Compared with the units the variant really sold in the 21 days from the origin.

Claude's calls:
- The unit is the variant (stock code, e.g. 85123A), as a reorder decision is; the
  season is learned per product (the first 5 digits), as the nightly job does.
- "Ran out" and "overstock" compare stock + order with the 21 days' sales in total;
  the timing inside the 21 days is ignored (the order arrives on day 7, and the stock
  is 7 days of the rate, so the shelf is empty before it only if the first week sold
  more than the rate).
- A learned season needs a confirmed SEASONAL code to be used by the app; here every
  product with a usable learned season is treated as if the owner had confirmed the
  fixed calendar season (winter, summer, back_to_school) that shares the most months
  with its learned months (calendar_code_for; a tie -> the first in that order). A
  learned season sharing no month with any of them: no calendar code, "plan".
"""

import sys
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from uuid import UUID

from app.forecast.backtest import window_starts
from app.forecast.simple import AVERAGE_DAYS
from app.reorder.decisions import reorder_input, season_with_learned
from app.reorder.load import ReorderData, VariantStock
from app.reorder.plan import reorder_plan
from app.reorder.trend import WINDOW_DAYS
from app.seasons.calendar import FIXED
from app.seasons.learn import (
    LearnedSeason,
    learn_season,
    month_units,
    season_months,
    usable_for_guard,
)
from app.seasons.load import SeasonTag
from app.settings.store_settings import StoreSettings
from scripts.backtest_simple import Daily
from scripts.online_retail import clean, read_rows

DATA = Path("/ml/data/online_retail_ii/online_retail_II.xlsx")
RESULTS = Path("/ml/results/backtest_decisions.md")
ORIGINS = 6
LEAD_DAYS = 7
COVER_DAYS = 14
AFTER_DAYS = LEAD_DAYS + COVER_DAYS  # 21: the days the stock + order must cover
STOCK_DAYS = 7
MIN_HISTORY_DAYS = 365
OVERSTOCK_FACTOR = 2
SETTINGS = StoreSettings(default_lead_time_days=LEAD_DAYS, cover_target_days=COVER_DAYS)
NO_SEASON = SeasonTag("all_year", True)
POLICIES = ("naive", "plan", "plan_calendar", "plan_season")
POLICY_NAMES = {
    "naive": "Naive: ceil(21 × rate) − stock",
    "plan": "Plan, no season (confirmed all_year)",
    "plan_calendar": "Plan + the matching calendar season",
    "plan_season": "Plan + calendar season, shortened by the learned season",
}


@dataclass(frozen=True)
class Outcome:
    """One variant at one origin: the imagined stock, what really sold, each order."""

    stock: int
    actual: int
    orders: dict[str, int]
    has_season: bool = False  # a learned season that passes usable_for_guard + a calendar code
    in_season: bool = True  # the origin is inside the calendar season (True without one)
    ends_soon: bool = False  # in season, and the season ends before origin + 21 days
    shortened: bool = False  # the learned end replaced the (later) calendar end


def calendar_code_for(learned: LearnedSeason) -> str | None:
    """The fixed calendar season sharing the most months with the learned months."""
    months = set(season_months(learned.start_month, learned.end_month))
    best, shared = None, 0
    for code, ((first, _), (last, _)) in FIXED.items():
        n = len(months & set(season_months(first, last)))
        if n > shared:
            best, shared = code, n
    return best


def rate_28(units: list[int], usable: list[bool]) -> Decimal:
    """average_28 as an exact Decimal (the same days: the last 28, usable only)."""
    sold = [u for u, ok in zip(units[-AVERAGE_DAYS:], usable[-AVERAGE_DAYS:], strict=True) if ok]
    return Decimal(sum(sold)) / len(sold) if sold else Decimal(0)


def _ceil(value: Decimal) -> int:
    return int(value.to_integral_value(rounding=ROUND_CEILING))


def _plan_order(
    v: VariantStock, origin: date, tag: SeasonTag, learned: LearnedSeason | None
) -> int:
    data = ReorderData(
        today=origin,
        settings=SETTINGS,
        lead_times={},
        seasons={v.product_id: tag},
        variants=[v],
        learned={} if learned is None else {v.product_id: learned},
    )
    i = reorder_input(data, v)
    plan = None if i is None else reorder_plan(i)
    return 0 if plan is None else plan.order_quantity


def outcome(
    units: list[int],
    usable: list[bool],
    actual: int,
    origin: date,
    product: UUID,
    learned: LearnedSeason | None,
) -> Outcome | None:
    """The three orders for one variant at `origin`; None when its rate is 0 (unknown).
    units/usable: its days before the origin, oldest first (the last is the day before)."""
    rate = rate_28(units, usable)
    if rate <= 0:
        return None
    stock = int((STOCK_DAYS * rate).to_integral_value(rounding=ROUND_HALF_UP))
    tail = 2 * WINDOW_DAYS  # the trend and the recent rate read only the last 56 days
    v = VariantStock(product, product, stock, rate, tuple(units[-tail:]), tuple(usable[-tail:]))
    orders = {
        "naive": max(0, _ceil(AFTER_DAYS * rate) - stock),
        "plan": _plan_order(v, origin, NO_SEASON, None),
    }
    code = None if learned is None or not usable_for_guard(learned) else calendar_code_for(learned)
    if code is None:
        orders["plan_calendar"] = orders["plan_season"] = orders["plan"]
        return Outcome(stock, actual, orders)
    tag = SeasonTag(code, True)
    orders["plan_calendar"] = _plan_order(v, origin, tag, None)
    orders["plan_season"] = _plan_order(v, origin, tag, learned)
    calendar_end, _ = season_with_learned(code, None, origin, LEAD_DAYS)
    end, inside = season_with_learned(code, learned, origin, LEAD_DAYS)
    soon = inside and end is not None and end < origin + timedelta(days=AFTER_DAYS)
    return Outcome(stock, actual, orders, True, inside, soon, end != calendar_end)


@dataclass
class Metrics:
    rows: int = 0
    ran_out: int = 0  # stock + order < actual
    overstock: int = 0  # stock + order > 2 × actual
    abs_error: int = 0  # Σ |stock + order − actual|
    ordered: int = 0  # Σ order
    actual: int = 0  # Σ actual

    def pct(self, count: int) -> str:
        return f"{count / self.rows:.1%}" if self.rows else "—"

    @property
    def mae(self) -> str:
        return f"{self.abs_error / self.rows:.2f}" if self.rows else "—"


def score(outcomes: list[Outcome], policy: str) -> Metrics:
    m = Metrics()
    for o in outcomes:
        have = o.stock + o.orders[policy]
        m.rows += 1
        m.ran_out += have < o.actual
        m.overstock += have > OVERSTOCK_FACTOR * o.actual
        m.abs_error += abs(have - o.actual)
        m.ordered += o.orders[policy]
        m.actual += o.actual
    return m


def metrics_table(outcomes: list[Outcome]) -> str:
    rows = [
        "| Policy | Rows | Ran out | Overstock | MAE (units) | Units ordered | Units sold |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for policy in POLICIES:
        m = score(outcomes, policy)
        rows.append(
            f"| {POLICY_NAMES[policy]} | {m.rows:,} | {m.pct(m.ran_out)} | {m.pct(m.overstock)} "
            f"| {m.mae} | {m.ordered:,} | {m.actual:,} |"
        )
    return "\n".join(rows)


@dataclass
class OriginResult:
    origin: date
    outcomes: list[Outcome] = field(default_factory=list)
    unknown_rate: int = 0  # old enough, but rate 0: no order from any policy
    learned: int = 0  # products with a learned season passing usable_for_guard


def report(results: list[OriginResult], first: date, last: date, minutes: float) -> str:
    """The markdown of ml/results/backtest_decisions.md. Pure, for the tests."""
    every = [o for r in results for o in r.outcomes]
    seasonal = [o for o in every if o.has_season]
    soon = [o for o in seasonal if o.ends_soon]
    outside = [o for o in seasonal if not o.in_season]
    shortened = [o for o in seasonal if o.shortened]
    origins = "\n".join(
        f"| {r.origin} | {r.origin + timedelta(days=AFTER_DAYS - 1)} | {len(r.outcomes):,} "
        f"| {r.unknown_rate:,} | {r.learned:,} | {sum(o.has_season for o in r.outcomes):,} "
        f"| {sum(o.ends_soon for o in r.outcomes):,} |"
        for r in results
    )
    changed = sum(o.orders["plan_season"] != o.orders["plan_calendar"] for o in every)
    return REPORT.format(
        generated=datetime.now().strftime("%Y-%m-%d"),
        minutes=minutes,
        first=first,
        last=last,
        n_origins=len(results),
        origins=origins,
        all=metrics_table(every),
        seasonal=metrics_table(seasonal),
        soon=metrics_table(soon),
        outside=metrics_table(outside),
        shortened=metrics_table(shortened),
        n_soon=len(soon),
        n_outside=len(outside),
        n_shortened=len(shortened),
        changed=changed,
        rows=len(every),
        verdict=verdict(every, soon, outside, shortened),
    )


def compare(
    label: str, rows: list[Outcome], base: str = "plan", policy: str = "plan_season"
) -> str:
    """One subset, policy `base` vs `policy` (the one with more season guard), and what
    it means.

    The judgement looks at running out AND overstock: the guard can only make orders
    smaller, so less overstock usually comes with more running out. That is a trade,
    not a win, and the text says so (never "better" from a lower MAE alone)."""
    plan, guard = score(rows, base), score(rows, policy)
    text = (
        f"{label} ({guard.rows:,} rows): {guard.ordered:,} units ordered instead of "
        f"{plan.ordered:,}; ran out {plan.pct(plan.ran_out)} -> {guard.pct(guard.ran_out)}, "
        f"overstock {plan.pct(plan.overstock)} -> {guard.pct(guard.overstock)}, "
        f"MAE {plan.mae} -> {guard.mae}."
    )
    out, over = guard.ran_out - plan.ran_out, guard.overstock - plan.overstock
    if out == over == 0:
        return text + " No difference in running out or overstock."
    if out <= 0 and over <= 0:
        return text + " Here it helps: less running out or overstock, and neither is worse."
    if out >= 0 and over >= 0:
        return text + " Here it does not help: neither running out nor overstock is better."
    if out > 0:
        return text + (
            " A trade, not a clear gain: fewer units left over, but more products run out"
            " (missed sales)."
        )
    return text + " A trade, not a clear gain: fewer run out, but more overstock."


def verdict(
    every: list[Outcome],
    soon: list[Outcome],
    outside: list[Outcome],
    shortened: list[Outcome] | None = None,
) -> str:
    """What the numbers say about the season guard, in plain words: the calendar season
    against no season, then the learned shortening against the calendar alone."""
    lines = []
    if soon:
        lines.append(compare("Season ends within 21 days (calendar + learned vs none)", soon))
    else:
        lines.append(
            "- No variant was inside a season ending within 21 days of an origin: this"
            " backtest says nothing about the season-ending cap."
        )
    if outside:
        lines.append(compare("Outside the calendar season (calendar vs none)", outside))
    if shortened:
        lines.append(
            compare(
                "Learned end earlier than the calendar's (learned vs calendar alone)",
                shortened,
                "plan_calendar",
            )
        )
    else:
        lines.append(
            "- The learned season never shortened a calendar season here: this backtest says"
            " nothing about it."
        )
    lines.append(compare("All rows, learned vs calendar alone", every, "plan_calendar"))
    return "\n".join(line if line.startswith("- ") else f"- {line}" for line in lines)


REPORT = """# Reorder decisions — backtest on a public dataset (S-5.3)

> **Simulation on a public UK wholesale gift-shop dataset — not a real store, no real
> stock history; it measures the order rule, not owner outcomes.**
> Online Retail II (UCI, CC BY 4.0), for development only, never shown as a real store
> (intent §9.1).

Generated by `make backtest-decisions` on {generated} (took {minutes:.0f} min). Do not edit by hand.

## Settings

- **Data:** {first} to {last} (the last day is cut: the data stops at midday). Cleaning and
  daily sales as in `ml/results/simple_methods.md` (`backend/scripts/online_retail.py`,
  S-2.1 stock-out and closed-day marks).
- **Origins:** the last {n_origins} four-week window starts. At each origin the history is
  rebuilt from the days before it only, with one exception: the shared loader
  (`scripts/online_retail.py`, also behind `ml/results/simple_methods.md` and `model.md`)
  removes a sale together with its cancellation once, on the whole dataset, so a sale
  before an origin that was cancelled up to 30 days AFTER it is already missing from the
  history before it (a small look-ahead, in the 28-day rate window). It hits all four
  policies the same way; its effect is likely small but was not measured. Apart from it,
  nothing after the origin is used except the units sold, to score.
- **Rows:** every variant (stock code) with at least 365 days since its first sale at the
  origin and a 28-day average above 0. A variant with average 0 gets no order from any
  policy (unknown rate) and is counted, not scored.
- **Rate:** the 28-day average on usable days (`app/forecast/simple.py`). This is what the
  reorder decisions use: the demand model did not beat it (`ml/results/model.md`), so
  `USE_MODEL` is False.
- **Imagined stock:** 7 × rate, rounded half up to whole units (the dataset has no stock).
- **Lead time 7 days, cover target 14 days** (the store defaults); the 21 days after the
  origin are what stock + order must cover.
- **Policies:**
  - *Naive*: ceil(21 × rate) − stock.
  - *Plan, no season*: `reorder_input` -> `reorder_plan` (the app's code), the season
    confirmed as all_year: no season cap; the falling-trend guard still applies.
  - *Plan + calendar season*: the same, as if the owner had confirmed the fixed calendar
    season (winter Nov–Mar, summer May–Sep, back to school Aug–Sep 15) that shares the most
    months with the product's own learned season. Outside it, no order; near its end, an
    order only to the season end.
  - *Plan + calendar season, shortened by the learned season*: the same, and the product's
    own season (`app/seasons/learn.py`, learned from the 24 full months before the origin's
    month only; only seasons passing `usable_for_guard`, ≥ 2 months) may make the season
    end EARLIER, through `season_with_learned`, the app's own function. It only makes an
    order smaller, never larger, and never blocks one by itself: inside the learned months,
    the learned end replaces the calendar's only when it is earlier and on or after the
    delivery day. Outside the learned months nothing changes.
  - Products with no usable learned season (or none sharing a month with a calendar
    season): all three plan policies are the same as *Plan, no season*.
- **Metrics** (each row is one ordering decision; an order of 0 counts):
  - *Ran out*: stock + order < units sold in the 21 days.
  - *Overstock*: stock + order > 2 × units sold in the 21 days.
  - *MAE*: mean of |stock + order − units sold|, in units.
  - Timing inside the 21 days is ignored (totals only).

| Origin | Last day scored | Rows | Rate 0 | Seasons usable | Rows with one | Ends ≤ 21 d |
|---|---|---:|---:|---:|---:|---:|
{origins}

*Rate 0*: old enough but no sale in the last 28 usable days (no order, not scored).
*Seasons usable*: products with a learned season passing `usable_for_guard` at the origin.
*Rows with one*: scored rows whose product has one. *Ends ≤ 21 d*: of those, inside the
(calendar or shortened) season with its end before origin + 21 days.

## All rows

{all}

## Rows whose product has a learned season (usable for the guard)

{seasonal}

## Season ends within 21 days of the origin (where the season-ending cap works)

{n_soon:,} rows.

{soon}

## Outside the calendar season at the origin (the calendar guard orders nothing)

{n_outside:,} rows.

{outside}

## The learned season ends earlier than the calendar's (where it shortens)

{n_shortened:,} rows.

{shortened}

## What it says

The learned season changed the order on {changed:,} of {rows:,} rows (against the
calendar season alone).

{verdict}

The season guards can only make an order smaller, so they move units from "overstock" to
"ran out";
a lower MAE alone does not make it better. Which side matters more (a missed sale or a unit
left on the shelf) is the owner's, and this backtest does not measure it.

Limits: a simulation on one public wholesale shop, with imagined stock and totals over 21
days. The calendar season is picked by code from the learned months (no owner confirmed
anything). Cancellations up to 30 days after an origin are removed from the history
before it (the shared loader's look-ahead above; effect likely small, not measured).
It says how the order RULE behaves on real sales, not what a real owner would have
earned or lost. A wholesale shop's lumpy orders make every policy miss often.
"""


def main() -> None:
    if not DATA.exists():
        sys.exit(f"{DATA} is missing. Run: make dataset")
    began = time.monotonic()
    print("Reading the dataset (a few minutes)...", flush=True)
    data = clean(read_rows(str(DATA)))
    first = min(s.day for s in data.sales)
    # The data stops at midday on its last day: that day is not complete.
    last = max(s.day for s in data.sales) - timedelta(days=1)
    product_of = {str(v.variant_id): v.product_id for v in data.variants}
    full = Daily(data, first, last)
    results = []
    for origin in window_starts(last, ORIGINS):
        print(f"Origin {origin}...", flush=True)
        past = Daily(data, first, origin - timedelta(days=1))
        learned = learned_seasons(past, product_of, origin)
        result = OriginResult(origin, learned=sum(usable_for_guard(s) for s in learned.values()))
        end = origin + timedelta(days=AFTER_DAYS - 1)
        for key, start in past.start.items():
            if (origin - start).days < MIN_HISTORY_DAYS:
                continue
            h = past.days(key, start, origin - timedelta(days=1))
            actual = sum(full.days(key, origin, end).units)
            product = product_of[key]
            o = outcome(
                list(h.units), list(h.usable), actual, origin, product, learned.get(product)
            )
            if o is None:
                result.unknown_rate += 1
            else:
                result.outcomes.append(o)
        results.append(result)
    text = report(results, first, last, (time.monotonic() - began) / 60)
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(text)
    print(text)
    print(f"\nWritten to ml/results/{RESULTS.name}")


def learned_seasons(past: Daily, product_of: dict[str, UUID], today: date) -> dict:
    """product -> its learned season, from the days before `today` only (as the nightly
    job: a product-day's units are its usable variant-days, usable if any variant was)."""
    days: dict[UUID, dict[date, list]] = defaultdict(dict)
    for key, start in past.start.items():
        per_day = days[product_of[key]]
        for n, (units, ok) in enumerate(zip(past.units[key], past.usable[key], strict=True)):
            day = start + timedelta(days=n)
            entry = per_day.setdefault(day, [0, False])
            if ok:
                entry[0] += units
                entry[1] = True
    out = {}
    for product, per_day in days.items():
        history = [(day, units, ok) for day, (units, ok) in sorted(per_day.items())]
        season = learn_season(month_units(history, today))
        if season is not None:
            out[product] = season
    return out


if __name__ == "__main__":
    main()
