"""Backtest of the demand model on Online Retail II (S-2.3).

Run: make dataset (once), then make backtest-model. Writes ml/results/model.md.
Use --windows N to run only the last N windows (a quick check, written to
ml/results/model_quick.md).

Same data, same cleaning, same 12 windows and same scored products and days as
scripts/backtest_simple.py, so the model is compared with the simple methods
on exactly the same ground. For each window a new model is trained on the
history as known the day before the window, then scored with WAPE.
"""

import argparse
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from app.forecast.backtest import Score, score_window, window_starts
from app.forecast.model import FEATURES, TRAIN_ORIGINS, train
from app.forecast.simple import HORIZON_DAYS, History, average_28, last_season
from scripts.backtest_simple import DATA, WINDOWS, Daily, pct
from scripts.online_retail import clean, read_rows

RESULTS = Path("/ml/results")
YOUNG_DAYS = 91  # a product with fewer days of history is "young"
AGES = ["young", "older"]


def split_by_age(histories: dict[str, History]) -> dict[str, dict[str, History]]:
    """Split the histories into young (< 91 days) and older products."""
    groups: dict[str, dict[str, History]] = {name: {} for name in AGES}
    for key, history in histories.items():
        group = "young" if len(history.units) < YOUNG_DAYS else "older"
        groups[group][key] = history
    return groups


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtest the demand model.")
    parser.add_argument("--windows", type=int, default=WINDOWS, help="run the last N windows")
    windows = parser.parse_args().windows
    if not 1 <= windows <= WINDOWS:
        sys.exit(f"--windows must be between 1 and {WINDOWS}")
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
    names = ["28-day average", "Last season", "Model"]
    totals = {name: Score() for name in names}
    by_age = {age: {"28-day average": Score(), "Model": Score()} for age in AGES}
    lines = []
    train_seconds: list[float] = []
    row_counts: list[int] = []
    settings: dict = {}
    for start in window_starts(last_day, windows):
        end = start + timedelta(days=HORIZON_DAYS - 1)
        past = Daily(data, first_day, start - timedelta(days=1))  # as known the day before
        histories = {
            key: past.days(key, past.start[key], start - timedelta(1)) for key in past.start
        }
        actuals = {key: full.days(key, start, end) for key in histories}

        trained = time.monotonic()
        model = train(histories, start, past.closed_days)
        train_seconds.append(time.monotonic() - trained)
        row_counts.append(model.training_rows)
        settings = model.regressor.get_params()

        # One predict call for all products. score_window asks for one product at a
        # time, so the method looks the answer up by the history object it is given.
        forecasts = model.forecast_many(histories)
        by_history = {id(histories[key]): forecast for key, forecast in forecasts.items()}

        def model_method(history: History, horizon: int, by_history=by_history):
            return by_history[id(history)]

        methods = {"28-day average": average_28, "Last season": last_season, "Model": model_method}
        scores = score_window(histories, actuals, methods)
        for name, score in scores.items():
            totals[name].add(score)

        groups = split_by_age(histories)
        for age, group in groups.items():
            age_scores = score_window(
                group,
                {key: actuals[key] for key in group},
                {"28-day average": average_28, "Model": model_method},
            )
            for name, score in age_scores.items():
                by_age[age][name].add(score)

        avg, season, mod = scores["28-day average"], scores["Last season"], scores["Model"]
        lines.append(
            f"| {start:%d %b %Y} – {end:%d %b %Y} | {avg.products:,} | {avg.actual:,} "
            f"| {pct(avg.wape_daily)} | {pct(avg.wape_total)} "
            f"| {pct(season.wape_daily)} | {pct(season.wape_total)} "
            f"| {pct(mod.wape_daily)} | {pct(mod.wape_total)} | {train_seconds[-1]:.0f} |"
        )
        print(lines[-1], flush=True)

    avg, season, mod = totals["28-day average"], totals["Last season"], totals["Model"]
    lines.append(
        f"| **All {windows} windows** | {avg.products:,} | {avg.actual:,} "
        f"| **{pct(avg.wape_daily)}** | **{pct(avg.wape_total)}** "
        f"| **{pct(season.wape_daily)}** | **{pct(season.wape_total)}** "
        f"| **{pct(mod.wape_daily)}** | **{pct(mod.wape_total)}** | {sum(train_seconds):.0f} |"
    )
    age_lines = []
    for age, label in [("young", f"young < {YOUNG_DAYS} days"), ("older", "older")]:
        a, m = by_age[age]["28-day average"], by_age[age]["Model"]
        age_lines.append(
            f"| {label} | {a.products:,} | {a.actual:,} | {pct(a.wape_daily)} "
            f"| {pct(a.wape_total)} | {pct(m.wape_daily)} | {pct(m.wape_total)} |"
        )

    keys = ["loss", "learning_rate", "max_iter", "max_leaf_nodes", "min_samples_leaf"]
    keys += ["l2_regularization", "early_stopping", "random_state"]
    report = REPORT.format(
        generated=datetime.now().strftime("%Y-%m-%d"),
        first=first_day,
        last=last_day,
        windows=windows,
        days=windows * HORIZON_DAYS,
        rows="\n".join(lines),
        age_rows="\n".join(age_lines),
        features=", ".join(f"`{f}`" for f in FEATURES),
        regressor="; ".join(f"{k} = {settings[k]}" for k in keys),
        origins=TRAIN_ORIGINS,
        min_rows=min(row_counts),
        max_rows=max(row_counts),
        minutes=(time.monotonic() - began) / 60,
    )
    name = "model.md" if windows == WINDOWS else "model_quick.md"
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / name).write_text(report)
    print(f"\nWritten to ml/results/{name}")


REPORT = """# Demand model — backtest results (S-2.3)

Generated by `make backtest-model` on {generated} (took {minutes:.0f} min). Do not edit by hand.

**Data:** Online Retail II (UCI, CC BY 4.0), one UK online gift shop, {first} to {last}.
For development and measurement only, never shown as a real store (intent §9.1).
Same cleaning, daily sales, windows and scored products and days as
`ml/results/simple_methods.md`, so the numbers can be compared directly.

**Split:** the last {windows} × 28 days, each window forecast only from the days before it;
a new model is trained for each window. **Horizon:** 28 days.
**Metric:** WAPE = Σ|sold − forecast| / Σ sold, lower is better.
- *Daily*: error day by day. *4-wk*: error in each product's 28-day total.

| Window | Products | Units | Avg daily | Avg 4-wk | Season daily | Season 4-wk | Model daily |\
 Model 4-wk | Train s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
{rows}

- *Avg*: the 28-day average. *Season*: last season. *Model*: the demand model.
- *Train s*: seconds to train the model for that window (the total in the last row).

By product age at the start of the window (all windows together):

| Age | Products | Units | Avg daily | Avg 4-wk | Model daily | Model 4-wk |
|---|---:|---:|---:|---:|---:|---:|
{age_rows}

**Model settings** (fixed, not tuned on these windows):
- Features: {features}
- HistGradientBoostingRegressor: {regressor}
- Training origins per window: {origins} (every 28 days back from the window)
- Training rows per window: {min_rows:,} to {max_rows:,}
"""


if __name__ == "__main__":
    main()
