"""Step 9: rolling-origin backtest — score every method on several past 28-day windows, not one.

Why: steps 6-8 measured each method on ONE validation window and ONE test window. One window
is one month of one shop: a lucky or unlucky month decides the winner. The test window is now
spent (TRAINING_PLAN rule: run on test once), so any later change to the model needs a new,
fair judge. A backtest gives one: pretend to stand at several past dates, forecast the next
28 trading days from what was known then, compare with what really sold, and repeat.

    fold 1        fold 2               fold K   | validation | test
    [train......][28 days]                      |  (used in  | (spent,
    [train..............][28 days]              |  step 7)   |  never
    [train...........................][28 days] |            |  touched)

Rules (same as steps 4-7, applied per fold):
- Each fold's window is FOLD_DAYS trading days; the folds sit back to back, all BEFORE the
  validation window, so neither validation nor test is scored again.
- Train = every row before the fold's first day. The model and the baselines are refit / recomputed
  per fold.
- Product statistics (`product_mean_units`, `price_ratio`) are rebuilt per fold from that
  fold's train only: `build_features(daily, train_end=fold.train_end)`. Reusing the step-4
  table would leak, because its statistics were computed up to 2011-10-05, after every fold.
- The step-4 leakage test (`check_features`) runs at each fold's origin.
- Products with no row before the fold (launched inside the window) are dropped from that fold
  and counted: no method has any history for them, and their row existing at all would reveal
  the launch.
- Each fold must have at least MIN_HISTORY_DAYS calendar days of history, so the yearly lag
  exists in training.

Honest caveat for the report: the two model configs come from step 7, chosen on the validation
window, which is AFTER every fold. Choosing settings on later data is mildly optimistic for the
model; the claim is "one fixed configuration, scored on K earlier windows".
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from aiaxon_ml.evaluate import bias, wape
from aiaxon_ml.features import HORIZON, TEST_DAYS, VALID_DAYS, build_features, check_features

FOLD_DAYS = HORIZON  # one fold = one full forecast horizon
DEFAULT_FOLDS = 8
MIN_HISTORY_DAYS = 365


@dataclass(frozen=True)
class Fold:
    number: int  # 1 = oldest
    start_t: int  # first trading day of the window (index in the shop calendar)
    end_t: int  # last trading day of the window (inclusive)
    train_end: pd.Timestamp  # last day the model may learn from (= the forecast origin)
    first_day: pd.Timestamp
    last_day: pd.Timestamp


def make_folds(calendar: pd.DatetimeIndex, n_folds: int = DEFAULT_FOLDS) -> list[Fold]:
    """K back-to-back windows of FOLD_DAYS trading days, ending just before validation."""
    valid_start = len(calendar) - TEST_DAYS - VALID_DAYS
    folds = []
    for number, k in enumerate(range(n_folds, 0, -1), start=1):
        start = valid_start - k * FOLD_DAYS
        history = (calendar[start] - calendar[0]).days
        if history < MIN_HISTORY_DAYS:
            raise ValueError(
                f"fold {number} starts after only {history} days of history "
                f"(need {MIN_HISTORY_DAYS}); use fewer folds"
            )
        end = start + FOLD_DAYS - 1
        folds.append(Fold(number, start, end, calendar[start - 1], calendar[start], calendar[end]))
    return folds


def fold_tables(daily: pd.DataFrame, fold: Fold, check: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """(train, window, info) for one fold, with product statistics from this fold's train only."""
    table, _ = build_features(daily, fold.train_end)
    if check:
        check_features(daily, table, fold.train_end)
    train = table[table["t"] < fold.start_t].reset_index(drop=True)
    window = table[(table["t"] >= fold.start_t) & (table["t"] <= fold.end_t)]
    new = ~window["stock_code"].isin(set(train["stock_code"]))
    info = {
        "fold": fold.number,
        "first_day": str(fold.first_day.date()),
        "last_day": str(fold.last_day.date()),
        "train_end": str(fold.train_end.date()),
        "train_rows": int(len(train)),
        "rows": int((~new).sum()),
        "products": int(window.loc[~new, "stock_code"].nunique()),
        "units": int(window.loc[~new, "units"].sum()),
        "dropped_new_products": int(window.loc[new, "stock_code"].nunique()),
        "dropped_new_units": int(window.loc[new, "units"].sum()),
    }
    assert window.loc[~new, "product_mean_units"].notna().all()
    return train, window[~new].reset_index(drop=True), info


def pooled_scores(df: pd.DataFrame, methods: list[str]) -> dict[str, dict[str, float]]:
    """Scores over ALL folds at once. `df` has fold, stock_code, units and one column per method.

    wape          = per product per day, summed over every fold.
    wape_28d_sum  = per product per FOLD on the window total (a product appears once per fold).
    Pooling weights each fold by how much it sold, like WAPE weights each product.
    """
    out = {}
    for m in methods:
        totals = df.groupby(["fold", "stock_code"])[["units", m]].sum()
        out[m] = {
            "wape": round(wape(df["units"], df[m]), 4),
            "wape_28d_sum": round(wape(totals["units"], totals[m]), 4),
            "bias": round(bias(df["units"], df[m]), 4),
        }
    return out


def head_to_head(per_fold: pd.DataFrame, a: str, b: str, metric: str) -> dict[str, float]:
    """How often method `a` beats `b` across folds on `metric` (lower is better), and by how much.

    `per_fold` has one row per (fold, method) with a column `metric`.
    """
    wide = per_fold.pivot(index="fold", columns="method", values=metric)
    diff = wide[a] - wide[b]  # negative = a is better
    return {
        "folds": int(len(diff)),
        "a_better": int((diff < 0).sum()),
        "mean_diff_points": round(float(diff.mean() * 100), 2),
        "worst_diff_points": round(float(diff.max() * 100), 2),
        "best_diff_points": round(float(diff.min() * 100), 2),
    }


def check_pooled_metrics() -> None:
    """Hand-computed example: 2 folds, 1 product, 2 days each."""
    df = pd.DataFrame({
        "fold": [1, 1, 2, 2],
        "stock_code": ["A", "A", "A", "A"],
        "units": [10, 0, 5, 5],
        "f": [5, 5, 5, 5],
    })
    s = pooled_scores(df, ["f"])["f"]
    assert np.isclose(s["wape"], 10 / 20)  # |5| + |5| + 0 + 0 = 10, sold 20
    assert np.isclose(s["wape_28d_sum"], 0.0)  # fold totals: 10 vs 10, 10 vs 10
    assert np.isclose(s["bias"], 0.0)
    per_fold = pd.DataFrame({
        "fold": [1, 1, 2, 2], "method": ["x", "y", "x", "y"], "wape": [0.5, 0.6, 0.7, 0.6],
    })
    h = head_to_head(per_fold, "x", "y", "wape")
    assert h["a_better"] == 1 and np.isclose(h["mean_diff_points"], 0.0)
