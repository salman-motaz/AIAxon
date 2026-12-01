"""Accuracy metrics for demand forecasts (used by steps 6 and 7).

WAPE (weighted absolute percentage error) = sum |actual - forecast| / sum actual.
  0 % = perfect. 50 % = the total size of the mistakes is half of everything sold.
  Unlike MAPE it does not explode on zero-sale days (54 % of our rows), and a mistake on a
  product that sells 100 a day weighs more than one on a product that sells 1 a week, which
  matches what a merchant cares about (units, money, stock).
Bias = sum forecast / sum actual - 1.
  +10 % = the forecast is 10 % too high overall (over-stocking); -10 % = too low (stock-outs).
  WAPE says how big the mistakes are, bias says which way they lean.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def wape(actual: pd.Series | np.ndarray, forecast: pd.Series | np.ndarray) -> float:
    actual = np.asarray(actual, dtype=float)
    forecast = np.asarray(forecast, dtype=float)
    if np.isnan(forecast).any():
        raise ValueError("forecast has missing values; fill them before scoring")
    total = actual.sum()
    if total == 0:
        raise ValueError("WAPE is undefined when nothing was sold")
    return float(np.abs(actual - forecast).sum() / total)


def bias(actual: pd.Series | np.ndarray, forecast: pd.Series | np.ndarray) -> float:
    actual = np.asarray(actual, dtype=float)
    forecast = np.asarray(forecast, dtype=float)
    return float(forecast.sum() / actual.sum() - 1)


def movers(train: pd.DataFrame) -> pd.Series:
    """Label each product "fast" or "slow" from the TRAINING period only.

    fast = mean daily units in train at or above the median product; slow = below.
    Using train only means the label never depends on the period being scored.
    """
    mean_units = train.groupby("stock_code")["units"].mean()
    return pd.Series(np.where(mean_units >= mean_units.median(), "fast", "slow"), index=mean_units.index)


def score(df: pd.DataFrame, forecast_col: str, mover: pd.Series) -> dict[str, dict[str, float]]:
    """WAPE and bias overall and for fast / slow movers. `df` has stock_code, units, forecast_col.

    wape         = per product per day (the strict one; daily wholesale spikes dominate it).
    wape_28d_sum = per product on the TOTAL of the window (28 trading days): the number that
                   matters for reorder quantity and stock-out date, where day-to-day timing
                   errors cancel out.
    """
    seg = df["stock_code"].map(mover)
    out: dict[str, dict[str, float]] = {}
    for name, mask in (("all", np.ones(len(df), bool)), ("fast", seg == "fast"), ("slow", seg == "slow")):
        part = df[mask]
        totals = part.groupby("stock_code")[["units", forecast_col]].sum()
        out[name] = {
            "wape": round(wape(part["units"], part[forecast_col]), 4),
            "wape_28d_sum": round(wape(totals["units"], totals[forecast_col]), 4),
            "bias": round(bias(part["units"], part[forecast_col]), 4),
            "rows": int(len(part)),
            "units": int(part["units"].sum()),
        }
    return out
