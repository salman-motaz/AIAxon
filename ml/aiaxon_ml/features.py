"""Step 4: features for a direct 28-trading-day-horizon demand model, with no leakage.

The one rule: for a target row (product p, trading day t), a feature may only use what was
known at the forecast ORIGIN = trading day t - 28. Then one model can forecast any of the
next 28 trading days without feeding its own predictions back in.

Time is measured on the shop's TRADING calendar (`t` = position of the day in it), not in
calendar days and not in a product's row number:
- The test window is the last 28 *trading* days (~33 calendar days, more over Christmas),
  so a lag of 28 *calendar* days would reach inside the window being forecast (= the future).
- The daily table has one row per trading day inside each product's life, but before a
  product's first sale there are no rows; looking up (product, t - k) returns NaN there
  instead of silently borrowing a row from another period.

Exception: the yearly lag uses the date 364 calendar days back (same weekday, a year ago).
It is always far before the origin, so it is safe; it is NaN if the shop was closed that day
or the product was not on sale yet.

Price: the daily median price is NOT used for the target day. Big wholesale orders get a lower
unit price, so the price paid on a day reveals how much was bought that day (Spearman -0.37
between relative price and relative volume, checked 2026-12-01). All price features use the
last price known at the origin instead.

Product-level statistics (mean demand, median price) come from the training period only,
so the validation and test periods never shape their own features.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

HORIZON = 28  # trading days between the origin and the furthest target
UNIT_LAGS = (28, 35, 42, 56)  # trading days; all >= HORIZON
YEAR_LAG_DAYS = 364  # calendar days (same weekday one year earlier)
ROLL_WINDOWS = (7, 28)  # trading days, on the series shifted by HORIZON
VALID_DAYS = 28  # validation = the 28 trading days before the test window
TEST_DAYS = 28  # test = the last 28 trading days

FEATURES = [
    *(f"units_lag_{k}" for k in UNIT_LAGS),
    "units_lag_364d",
    *(f"units_roll_mean_{w}" for w in ROLL_WINDOWS),
    *(f"units_roll_std_{w}" for w in ROLL_WINDOWS),
    "day_of_week",
    "month",
    "week_of_year",
    "days_to_christmas",
    "first_day_after_closure",
    "price_at_origin",
    "price_ratio",
    "price_change_28",
    "days_since_first_sale",
    "product_mean_units",
]


def default_train_end(calendar: pd.DatetimeIndex) -> pd.Timestamp:
    """Last training day: everything before the validation and test windows (TRAINING_PLAN step 5)."""
    return calendar[-(VALID_DAYS + TEST_DAYS + 1)]


def _lookup(daily: pd.DataFrame, col: str, key: pd.Series, by: str) -> pd.Series:
    """Value of `col` for the same product at another row identified by `key` (a `t` or a `date`)."""
    src = daily[["stock_code", by, col]].rename(columns={by: "_key", col: "_val"})
    left = pd.DataFrame({"stock_code": daily["stock_code"].to_numpy(), "_key": key.to_numpy()})
    return left.merge(src, on=["stock_code", "_key"], how="left")["_val"].to_numpy()


def _days_to_christmas(dates: pd.Series) -> pd.Series:
    """Calendar days until the next 25 December (0 on Christmas day itself)."""
    this_year = pd.to_datetime(dates.dt.year.astype(str) + "-12-25")
    next_year = pd.to_datetime((dates.dt.year + 1).astype(str) + "-12-25")
    target = this_year.where(dates <= this_year, next_year)
    return (target - dates).dt.days


def build_features(
    daily: pd.DataFrame, train_end: pd.Timestamp | None = None
) -> tuple[pd.DataFrame, dict[str, object]]:
    """Return (table, report). `daily` is the step-3 table (stock_code, date, units, price, ...).

    The table keeps stock_code, date, t and the target `units`, plus every column in FEATURES.
    Missing values stay NaN (HistGradientBoostingRegressor handles them natively).
    """
    daily = daily[["stock_code", "date", "units", "price"]].sort_values(["stock_code", "date"])
    calendar = pd.DatetimeIndex(sorted(daily["date"].unique()))
    if train_end is None:
        train_end = default_train_end(calendar)
    t_of = pd.Series(np.arange(len(calendar)), index=calendar)
    out = daily.assign(t=daily["date"].map(t_of).to_numpy()).reset_index(drop=True)

    # --- Lags of units (trading days) and the yearly lag (calendar days). ---
    for k in UNIT_LAGS:
        out[f"units_lag_{k}"] = _lookup(out, "units", out["t"] - k, by="t")
    out["units_lag_364d"] = _lookup(
        out, "units", out["date"] - pd.Timedelta(days=YEAR_LAG_DAYS), by="date"
    )

    # --- Rolling stats on the series shifted by HORIZON, so the newest value used is the origin. ---
    # Rows of one product are consecutive trading days (checked in step 3), so a rolling window
    # over rows equals a window over trading days. Full windows only (min_periods = window).
    shifted = pd.Series(out[f"units_lag_{HORIZON}"])
    grouped = shifted.groupby(out["stock_code"])
    for w in ROLL_WINDOWS:
        out[f"units_roll_mean_{w}"] = grouped.transform(lambda s, w=w: s.rolling(w, min_periods=w).mean())
        out[f"units_roll_std_{w}"] = grouped.transform(lambda s, w=w: s.rolling(w, min_periods=w).std())

    # --- Calendar of the target day (known in advance). ---
    out["day_of_week"] = out["date"].dt.day_of_week
    out["month"] = out["date"].dt.month
    out["week_of_year"] = out["date"].dt.isocalendar().week.astype("int64").to_numpy()
    out["days_to_christmas"] = _days_to_christmas(out["date"])
    # Closure = at least one closed day since the previous trading day that is NOT a Saturday
    # (Saturday is the normal weekly closure). Flags bank holidays and the Christmas break,
    # including a Monday holiday (Sunday -> Tuesday).
    all_days = pd.date_range(calendar[0], calendar[-1], freq="D")
    unusual_closed = all_days[~all_days.isin(calendar) & (all_days.day_of_week != 5)]
    prev_trading = calendar[np.searchsorted(calendar, unusual_closed) - 1]
    next_trading = calendar[np.searchsorted(calendar, unusual_closed)]
    assert (prev_trading < unusual_closed).all()
    first_after = pd.Series(calendar.isin(next_trading).astype("int64"), index=calendar)
    out["first_day_after_closure"] = out["date"].map(first_after)

    # --- Price known at the origin (last price seen on or before t - HORIZON). ---
    # Step 3 already carries the price forward on zero days, so the price at t - 28 is the
    # last price customers saw at the origin.
    out["price_at_origin"] = _lookup(out, "price", out["t"] - HORIZON, by="t")
    price_56 = _lookup(out, "price", out["t"] - 2 * HORIZON, by="t")
    out["price_change_28"] = out["price_at_origin"] / price_56 - 1

    # --- Product statistics from the training period only. ---
    train = out[out["date"] <= train_end]
    median_price = train.groupby("stock_code")["price"].median()
    mean_units = train.groupby("stock_code")["units"].mean()
    out["price_ratio"] = out["price_at_origin"] / out["stock_code"].map(median_price)
    out["product_mean_units"] = out["stock_code"].map(mean_units)

    # Days from the product's first sale to the ORIGIN (not to the target day). Negative =
    # the product had not launched yet at the origin; the model then has no history for it.
    first_sale = out.groupby("stock_code")["date"].transform("min")
    origin_date = pd.Series(calendar[np.clip(out["t"] - HORIZON, 0, None)])
    out["days_since_first_sale"] = (origin_date - first_sale).dt.days
    out.loc[out["t"] < HORIZON, "days_since_first_sale"] = np.nan  # origin before the data starts

    table = out[["stock_code", "date", "t", "units", *FEATURES]]
    report: dict[str, object] = {
        "rows": int(len(table)),
        "products": int(table["stock_code"].nunique()),
        "features": len(FEATURES),
        "horizon_trading_days": HORIZON,
        "train_end": str(pd.Timestamp(train_end).date()),
        "valid_days": VALID_DAYS,
        "test_days": TEST_DAYS,
        "products_without_training_rows": int(table["product_mean_units"].isna().groupby(table["stock_code"]).all().sum()),
        "share_missing": {c: round(float(table[c].isna().mean()), 4) for c in FEATURES if table[c].isna().any()},
    }
    return table, report


def check_features(daily: pd.DataFrame, table: pd.DataFrame, train_end: pd.Timestamp, seed: int = 0) -> int:
    """Run the step-4 checks; return how many rows the leakage test compared.

    1. Spot check: lags and the 28-day rolling mean equal a slow direct recomputation.
    2. Leakage test: scramble every value AFTER the origin `train_end`, rebuild, and require the
       features of the next HORIZON trading days to be identical. A feature that peeks at the
       future fails this test.
    """
    rng = np.random.default_rng(seed)
    calendar = pd.DatetimeIndex(sorted(daily["date"].unique()))
    by_product = {code: g.set_index("date")["units"] for code, g in daily.groupby("stock_code")}
    for i in rng.choice(len(table), min(300, len(table)), replace=False):
        row = table.iloc[i]
        series = by_product[row["stock_code"]]
        t = int(row["t"])
        for k in (28, 56):
            expected = series.get(calendar[t - k], np.nan) if t - k >= 0 else np.nan
            assert np.isclose(row[f"units_lag_{k}"], expected, equal_nan=True), (row["stock_code"], row["date"], k)
        window = [series.get(calendar[j], np.nan) for j in range(t - HORIZON - 27, t - HORIZON + 1) if j >= 0]
        expected = np.mean(window) if len(window) == 28 and not np.isnan(window).any() else np.nan
        assert np.isclose(row["units_roll_mean_28"], expected, equal_nan=True), (row["stock_code"], row["date"])

    origin_t = int(np.searchsorted(calendar, train_end))
    future = daily["date"] > calendar[origin_t]
    scrambled = daily.copy()
    scrambled.loc[future, "units"] = rng.integers(0, 10_000, future.sum())
    scrambled.loc[future, "price"] = rng.uniform(0.01, 100, future.sum())
    table_s, _ = build_features(scrambled, train_end)
    window = (table["t"] > origin_t) & (table["t"] <= origin_t + HORIZON)
    assert window.sum() > 0
    a = table.loc[window, FEATURES].reset_index(drop=True)
    b = table_s.loc[window, FEATURES].reset_index(drop=True)
    pd.testing.assert_frame_equal(a, b, check_dtype=False)
    assert (table.loc[window, "units"].to_numpy() != table_s.loc[window, "units"].to_numpy()).any()
    return int(window.sum())
