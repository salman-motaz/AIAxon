"""Run step 6: python run_baselines.py            (scores the VALIDATION window)
           python run_baselines.py --test     (scores the TEST window: only for the final report)

Writes data/processed/baselines_<window>.json.
"""
import json
import sys
from pathlib import Path

import numpy as np

from aiaxon_ml.baselines import BASELINES, add_baselines
from aiaxon_ml.evaluate import bias, movers, score, wape
from aiaxon_ml.split import load_features, time_split

OUT = Path(__file__).parent / "data/processed"
window = "test" if "--test" in sys.argv else "valid"

# --- Check the metrics on numbers small enough to verify by hand. ---
assert wape([10, 0, 10], [10, 0, 10]) == 0.0
assert wape([10, 0, 10], [5, 5, 10]) == 0.5  # (5 + 5 + 0) / 20
assert bias([10, 10], [12, 13]) == 0.25  # 25 / 20 - 1
assert np.isclose(wape([4, 0], [0, 4]), 2.0)  # mistakes can exceed 100 %

parts = time_split(load_features(OUT / "features.csv.gz"))
mover = movers(parts["train"])
scored, fallback = add_baselines(parts[window])
assert scored[list(BASELINES)].notna().all().all(), "a row has no forecast"

report = {
    "window": window,
    "first_day": str(scored["date"].min().date()),
    "last_day": str(scored["date"].max().date()),
    "fast_products": int((mover == "fast").sum()),
    "slow_products": int((mover == "slow").sum()),
    "fallback_share": fallback,
    "scores": {name: score(scored, name, mover) for name in BASELINES},
}
(OUT / f"baselines_{window}.json").write_text(json.dumps(report, indent=2))
print(json.dumps(report, indent=2))
