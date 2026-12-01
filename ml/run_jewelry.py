"""Step 8, data part: run steps 2-6 on the REES46 jewelry store with the SAME code and rules.

  python run_jewelry.py
  python run_model.py --select --dataset jewelry
  python run_model.py --test   --dataset jewelry      (once)

Writes data/processed/jewelry/: sales_clean, daily, features (csv.gz), and one report per step.
"""
import json
from pathlib import Path

from aiaxon_ml.baselines import BASELINES, add_baselines
from aiaxon_ml.daily import MIN_SELLING_DAYS, check_daily, daily_table
from aiaxon_ml.evaluate import movers, score
from aiaxon_ml.features import build_features, check_features, default_train_end
from aiaxon_ml.jewelry import load_jewelry
from aiaxon_ml.split import check_split, split_report, time_split

ROOT = Path(__file__).parent
RAW = ROOT / "data/raw/rees46_jewelry/jewelry.zip"
OUT = ROOT / "data/processed/jewelry"
OUT.mkdir(parents=True, exist_ok=True)


def save(name: str, report: dict) -> None:
    (OUT / f"{name}.json").write_text(json.dumps(report, indent=2))
    print(f"--- {name}\n{json.dumps(report, indent=2)}")


sales, clean_report = load_jewelry(RAW)
sales.to_csv(OUT / "sales_clean.csv.gz", index=False, compression="gzip")
save("cleaning_report", clean_report)

daily, daily_report = daily_table(sales)
check_daily(sales, daily, MIN_SELLING_DAYS)
daily.to_csv(OUT / "daily.csv.gz", index=False, compression="gzip")
save("daily_report", daily_report)

calendar = sorted(daily["date"].unique())
train_end = default_train_end(__import__("pandas").DatetimeIndex(calendar))
table, features_report = build_features(daily, train_end)
features_report["leakage_test_rows"] = check_features(daily, table, train_end)
table.to_csv(OUT / "features.csv.gz", index=False, compression="gzip")
save("features_report", features_report)

parts = time_split(table)
check_split(table, parts)
save("split_report", split_report(parts))

mover = movers(parts["train"])
valid_b, fallback = add_baselines(parts["valid"])
save("baselines_valid", {
    "window": "valid",
    "fallback_share": fallback,
    "scores": {name: score(valid_b, name, mover) for name in BASELINES},
})
print("all checks passed")
