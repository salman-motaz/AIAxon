"""Run step 5: python run_split.py

Reads data/processed/features.csv.gz, splits it by time, checks the split and writes
data/processed/split_report.json. It does not write the three parts to disk: steps 6-7
call `time_split(load_features(...))` directly, so there is one source of truth.
"""
import json
from pathlib import Path

from aiaxon_ml.split import check_split, load_features, split_report, time_split

OUT = Path(__file__).parent / "data/processed"

table = load_features(OUT / "features.csv.gz")
parts = time_split(table)
check_split(table, parts)
report = split_report(parts)
(OUT / "split_report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
print("all split checks passed")
