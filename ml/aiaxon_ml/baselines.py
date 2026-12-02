"""Step 6: two simple forecasts that any real model must beat.

(a) seasonal naive: units 28 trading days earlier (`units_lag_28`), i.e. "same as at the origin".
(b) mean 28: mean units of the 28 trading days ending at the origin (`units_roll_mean_28`).

Both read only features built in step 4, so they obey the same no-leakage rule as the model
(everything known 28 trading days before the target day).

Fallback: when a baseline has no value (the product is younger than its look-back, or its
window touches days before launch), we use the product's mean daily units in TRAINING. Every
row then has a forecast, so all methods are scored on exactly the same rows. The share of rows
that used the fallback is reported, so its effect is visible.
"""

from __future__ import annotations

import pandas as pd

BASELINES = {
    "seasonal_naive": "units_lag_28",
    "mean_28": "units_roll_mean_28",
}


def add_baselines(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, float]]:
    """Return (df with one forecast column per baseline, share of rows that used the fallback)."""
    df = df.copy()
    fallback_share: dict[str, float] = {}
    for name, col in BASELINES.items():
        missing = df[col].isna()
        df[name] = df[col].fillna(df["product_mean_units"])
        fallback_share[name] = round(float(missing.mean()), 4)
    return df, fallback_share
