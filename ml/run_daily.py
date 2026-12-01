"""Run step 3 end to end: python run_daily.py

Reads data/processed/sales_clean.csv.gz, writes data/processed/daily.csv.gz and daily_report.json,
and checks the rules of TRAINING_PLAN.md (Step 3) on the result before saving.
"""
import json
import time
from pathlib import Path

import pandas as pd

from aiaxon_ml.daily import MIN_SELLING_DAYS, check_daily, daily_table

ROOT = Path(__file__).parent
OUT = ROOT / "data/processed"

t = time.time()
sales = pd.read_csv(
    OUT / "sales_clean.csv.gz",
    dtype={"invoice": str, "stock_code": str},
    parse_dates=["invoice_date", "date"],
)
daily, report = daily_table(sales)
check_daily(sales, daily, MIN_SELLING_DAYS)

daily.to_csv(OUT / "daily.csv.gz", index=False, compression="gzip")
(OUT / "daily_report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
print(f"all checks passed; done in {time.time()-t:.0f}s")
