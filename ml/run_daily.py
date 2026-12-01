"""Run step 3 end to end: python run_daily.py

Reads data/processed/sales_clean.csv.gz, writes data/processed/daily.csv.gz and daily_report.json,
and checks the rules of TRAINING_PLAN.md (Step 3) on the result before saving.
"""
import json
import time
from pathlib import Path

import pandas as pd

from aiaxon_ml.daily import daily_table, trading_calendar

ROOT = Path(__file__).parent
OUT = ROOT / "data/processed"

t = time.time()
sales = pd.read_csv(
    OUT / "sales_clean.csv.gz",
    dtype={"invoice": str, "stock_code": str},
    parse_dates=["invoice_date", "date"],
)
daily, report = daily_table(sales)

# --- Checks: each one is a rule from the plan. Fail loudly instead of saving a wrong table. ---
calendar = set(trading_calendar(sales))
kept = sales[sales["stock_code"].isin(daily["stock_code"].unique())]
assert set(daily["date"]) <= calendar, "a row falls on a closed day"
assert not daily.duplicated(["stock_code", "date"]).any(), "duplicate product/day rows"
assert daily["units"].sum() == kept["quantity"].sum(), "units lost or invented"
assert daily["price"].notna().all(), "missing price"
assert (daily["units"] >= 0).all()
span = daily.groupby("stock_code")["date"].agg(["min", "max", "size"])
sold = daily[daily["units"] > 0].groupby("stock_code")["date"].agg(["min", "max", "size"])
assert (span["min"] == sold["min"]).all() and (span["max"] == sold["max"]).all(), "zeros outside first/last sale"
assert (sold["size"] >= report["min_selling_days"]).all()
# Each product has exactly one row per trading day inside its life (no gaps).
cal = pd.Series(sorted(calendar))
expected = span.apply(lambda r: int(((cal >= r["min"]) & (cal <= r["max"])).sum()), axis=1)
assert (expected == span["size"]).all(), "missing trading days inside a product's life"

daily.to_csv(OUT / "daily.csv.gz", index=False, compression="gzip")
(OUT / "daily_report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
print(f"all checks passed; done in {time.time()-t:.0f}s")
