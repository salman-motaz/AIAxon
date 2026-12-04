"""Run step 4 end to end: python run_features.py

Reads data/processed/daily.csv.gz, writes data/processed/features.csv.gz and features_report.json.
Before saving it runs `check_features`: a spot check against a slow recomputation, and a
leakage test (scramble the future, require the next 28 trading days' features to be unchanged).
"""
import json
import time
from pathlib import Path

import pandas as pd

from aiaxon_ml.features import build_features, check_features, default_train_end

ROOT = Path(__file__).parent
OUT = ROOT / "data/processed"

t0 = time.time()
daily = pd.read_csv(OUT / "daily.csv.gz", dtype={"stock_code": str}, parse_dates=["date"])
train_end = default_train_end(pd.DatetimeIndex(sorted(daily["date"].unique())))
table, report = build_features(daily, train_end)
checked = check_features(daily, table, train_end)

table.to_csv(OUT / "features.csv.gz", index=False, compression="gzip")
(OUT / "features_report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
print(f"spot check + leakage test passed ({checked:,} rows checked); done in {time.time()-t0:.0f}s")
