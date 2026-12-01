"""Step 5: split the feature table by TIME into train / validation / test.

Never split randomly: with a random split, the model trains on days that come after the
days it is tested on, so it "knows the future" and the accuracy looks better than it will
ever be in a real store.

Windows are counted in trading days on the shop's calendar (column `t`):
    test       = the last TEST_DAYS trading days
    validation = the VALID_DAYS trading days before the test window
    train      = everything before validation
The train window ends exactly on `default_train_end`, the date step 4 used for the
product statistics, so those statistics never saw validation or test data.

Use: validation to compare and tune models (steps 6-7); test ONCE, at the end, for the
numbers in the report. Looking at test results while tuning turns test into validation.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from aiaxon_ml.features import FEATURES, TEST_DAYS, VALID_DAYS, default_train_end

SPLITS = ("train", "valid", "test")


def load_features(path: Path) -> pd.DataFrame:
    """Read the step-4 table with the right dtypes."""
    return pd.read_csv(path, dtype={"stock_code": str}, parse_dates=["date"])


def time_split(table: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Return {"train": ..., "valid": ..., "test": ...}, split on the trading-day index `t`."""
    last_t = int(table["t"].max())
    test_start = last_t - TEST_DAYS + 1
    valid_start = test_start - VALID_DAYS
    masks = {
        "train": table["t"] < valid_start,
        "valid": (table["t"] >= valid_start) & (table["t"] < test_start),
        "test": table["t"] >= test_start,
    }
    return {name: table[mask].reset_index(drop=True) for name, mask in masks.items()}


def split_report(parts: dict[str, pd.DataFrame]) -> dict[str, object]:
    """Size and shape of each window, so the split can be checked and quoted in the report."""
    report: dict[str, object] = {}
    train_products = set(parts["train"]["stock_code"])
    for name in SPLITS:
        df = parts[name]
        report[name] = {
            "first_day": str(df["date"].min().date()),
            "last_day": str(df["date"].max().date()),
            "trading_days": int(df["t"].nunique()),
            "rows": int(len(df)),
            "products": int(df["stock_code"].nunique()),
            "units": int(df["units"].sum()),
            "share_zero": round(float((df["units"] == 0).mean()), 4),
            "products_not_in_train": int(len(set(df["stock_code"]) - train_products)),
        }
    return report


def check_split(table: pd.DataFrame, parts: dict[str, pd.DataFrame]) -> None:
    """Fail loudly if the split breaks a rule of TRAINING_PLAN.md step 5."""
    calendar = pd.DatetimeIndex(sorted(table["date"].unique()))
    assert sum(len(p) for p in parts.values()) == len(table), "rows lost or duplicated"
    assert parts["train"]["t"].max() < parts["valid"]["t"].min(), "train overlaps validation"
    assert parts["valid"]["t"].max() < parts["test"]["t"].min(), "validation overlaps test"
    assert parts["valid"]["t"].nunique() == VALID_DAYS
    assert parts["test"]["t"].nunique() == TEST_DAYS
    assert parts["test"]["date"].max() == calendar[-1], "test is not the last window"
    assert parts["train"]["date"].max() == default_train_end(calendar), (
        "train does not end on the date step 4 used for product statistics"
    )
    assert set(FEATURES) <= set(table.columns)
