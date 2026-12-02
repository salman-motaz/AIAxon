"""Run step 4 end to end: python run_features.py

Reads data/processed/daily.csv.gz, writes data/processed/features.csv.gz and features_report.json.
Before saving it runs two checks:
1. Spot check: lag and rolling values equal a direct, slow recomputation for random rows.
2. Leakage test: scramble every value AFTER an origin day, rebuild, and require that the
   features of the next 28 trading days did not change. If a feature peeked at the future,
   this test fails.
"""
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

from aiaxon_ml.features import FEATURES, HORIZON, build_features, default_train_end

ROOT = Path(__file__).parent
OUT = ROOT / "data/processed"

t0 = time.time()
daily = pd.read_csv(OUT / "daily.csv.gz", dtype={"stock_code": str}, parse_dates=["date"])
calendar = pd.DatetimeIndex(sorted(daily["date"].unique()))
train_end = default_train_end(calendar)
table, report = build_features(daily, train_end)

# --- 1. Spot check against a direct recomputation. ---
rng = np.random.default_rng(0)
by_product = {code: g.set_index("date")["units"] for code, g in daily.groupby("stock_code")}
for i in rng.choice(len(table), 300, replace=False):
    row = table.iloc[i]
    series = by_product[row["stock_code"]]
    t = int(row["t"])
    for k in (28, 56):
        expected = series.get(calendar[t - k], np.nan) if t - k >= 0 else np.nan
        assert np.isclose(row[f"units_lag_{k}"], expected, equal_nan=True), (row["stock_code"], row["date"], k)
    window = [series.get(calendar[j], np.nan) for j in range(t - HORIZON - 27, t - HORIZON + 1) if j >= 0]
    expected = np.mean(window) if len(window) == 28 and not np.isnan(window).any() else np.nan
    assert np.isclose(row["units_roll_mean_28"], expected, equal_nan=True), (row["stock_code"], row["date"])

# --- 2. Leakage test. ---
origin_t = int(np.searchsorted(calendar, train_end))
future = daily["date"] > calendar[origin_t]
scrambled = daily.copy()
scrambled.loc[future, "units"] = rng.integers(0, 10_000, future.sum())
scrambled.loc[future, "price"] = rng.uniform(0.01, 100, future.sum())
table_s, _ = build_features(scrambled, train_end)
window = (table["t"] > origin_t) & (table["t"] <= origin_t + HORIZON)
a = table.loc[window, FEATURES].reset_index(drop=True)
b = table_s.loc[window, FEATURES].reset_index(drop=True)
pd.testing.assert_frame_equal(a, b, check_dtype=False)
assert window.sum() > 0
# Sanity: the scramble really changed the targets, so the test was not vacuous.
assert (table.loc[window, "units"].to_numpy() != table_s.loc[window, "units"].to_numpy()).any()

table.to_csv(OUT / "features.csv.gz", index=False, compression="gzip")
(OUT / "features_report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
print(f"spot check + leakage test passed ({int(window.sum()):,} rows checked); done in {time.time()-t0:.0f}s")
