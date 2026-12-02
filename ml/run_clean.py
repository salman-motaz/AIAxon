"""Run step 2 end to end: python run_clean.py"""
import json
import time
from pathlib import Path

from aiaxon_ml.clean import clean, load_raw

ROOT = Path(__file__).parent
t = time.time()
raw = load_raw(ROOT / "data/raw/online+retail+ii.zip", ROOT / "data/interim/online_retail_ii.csv.gz")
print(f"loaded {len(raw):,} rows in {time.time()-t:.0f}s", flush=True)
sales, returns, report = clean(raw)
out = ROOT / "data/processed"
out.mkdir(parents=True, exist_ok=True)
sales.to_csv(out / "sales_clean.csv.gz", index=False, compression="gzip")
returns.to_csv(out / "returns.csv.gz", index=False, compression="gzip")
(out / "cleaning_report.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
print(f"done in {time.time()-t:.0f}s")
