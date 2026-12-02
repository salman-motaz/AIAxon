# AIAxon — ML

Demand forecasting first (see `docs/intent.md`, §6 and §9.1). Public data is used to develop and measure the
method; in production each store's model trains on that store's own data.

| Step | What | Where |
|---|---|---|
| 1 | Online Retail II (UCI, CC BY 4.0) in `data/raw/` | done |
| 2 | Clean: sales vs returns, remove fees/adjustments and cancelled sales | `notebooks/01_clean.ipynb`, `aiaxon_ml/clean.py` |
| 3 | Daily table: one row per product per trading day | `aiaxon_ml/daily.py`, `run_daily.py` |
| 4 | Features (direct 28-trading-day horizon, leakage-tested) | `aiaxon_ml/features.py`, `run_features.py` |
| 5 | Time split (train / valid / test by trading day) | `aiaxon_ml/split.py`, `run_split.py` |
| 6 | Baselines (seasonal naive, mean 28) + WAPE/bias | `aiaxon_ml/baselines.py`, `aiaxon_ml/evaluate.py`, `run_baselines.py` |
| 7 | HistGradientBoosting vs baselines (select on validation, test once) | `aiaxon_ml/model.py`, `run_model.py`, `reports/figures/` |
| 8 | Same pipeline on REES46 jewelry store (generalisation) | `aiaxon_ml/jewelry.py`, `run_jewelry.py`, `run_model.py --dataset jewelry` |
| 9 | Rolling-origin backtest (8 × 28 trading days; the judge for any model change) | `aiaxon_ml/backtest.py`, `run_backtest.py [--dataset jewelry]` |
| 10 | Choose the model on the backtest: 28-day WAPE with \|bias\| ≤ 5 % | `run_backtest.py --select`, `run_backtest.py --confirm` |

**Full plan and current state: `TRAINING_PLAN.md`.**

Run everything from this folder. `data/` is not committed to Git.
