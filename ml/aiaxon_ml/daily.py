"""Step 3: turn clean sale lines into a daily table (one row per product per trading day).

Rules (from TRAINING_PLAN.md, Step 3):
1. Calendar = trading days only (days the shop sold anything). Closed days
   (Saturdays, bank holidays, Christmas) are NOT rows: a closed day is not zero demand.
2. Per product per day: units = sum of quantity, price = median unit price.
3. Zeros are filled only between a product's first and last sale, on trading days.
4. Only products with at least `min_selling_days` days with a sale are kept.
5. On zero-sale days the price is the last known price (carried forward).
"""

from __future__ import annotations

import pandas as pd

MIN_SELLING_DAYS = 100


def trading_calendar(sales: pd.DataFrame) -> pd.DatetimeIndex:
    """Every date on which the shop sold at least one product, sorted."""
    return pd.DatetimeIndex(sorted(sales["date"].unique()), name="date")


def daily_table(
    sales: pd.DataFrame, min_selling_days: int = MIN_SELLING_DAYS
) -> tuple[pd.DataFrame, dict[str, object]]:
    """Return (daily, report).

    daily columns: stock_code, date, units (int), price (float), price_carried (bool:
    True when no sale that day and the price was carried forward).
    """
    calendar = trading_calendar(sales)

    # Rule 2: one row per product per day with a sale.
    per_day = (
        sales.groupby(["stock_code", "date"], as_index=False)
        .agg(units=("quantity", "sum"), price=("unit_price", "median"))
    )

    # Rule 4: keep products with enough selling days to learn from.
    selling_days = per_day.groupby("stock_code").size()
    kept = selling_days[selling_days >= min_selling_days].index
    per_day = per_day[per_day["stock_code"].isin(kept)]

    # Rules 1 + 3: product x trading day, limited to each product's [first sale, last sale].
    span = per_day.groupby("stock_code")["date"].agg(first="min", last="max").reset_index()
    grid = span.merge(pd.DataFrame({"date": calendar}), how="cross")
    grid = grid[(grid["date"] >= grid["first"]) & (grid["date"] <= grid["last"])]
    grid = grid[["stock_code", "date"]]

    daily = grid.merge(per_day, on=["stock_code", "date"], how="left")
    daily = daily.sort_values(["stock_code", "date"]).reset_index(drop=True)

    # Zero on an open day inside the product's life = real zero demand.
    daily["price_carried"] = daily["units"].isna()
    daily["units"] = daily["units"].fillna(0).astype("int64")

    # Rule 5: the first row of every product is a sale day, so ffill never crosses products
    # with a missing value; groupby makes that explicit anyway.
    daily["price"] = daily.groupby("stock_code")["price"].ffill()

    report: dict[str, object] = {
        "trading_days": len(calendar),
        "first_day": str(calendar.min().date()),
        "last_day": str(calendar.max().date()),
        "products_in": int(selling_days.size),
        "min_selling_days": min_selling_days,
        "products_kept": int(len(kept)),
        "rows": int(len(daily)),
        "zero_rows": int((daily["units"] == 0).sum()),
        "share_zero": round(float((daily["units"] == 0).mean()), 4),
        "units_kept": int(daily["units"].sum()),
        "units_in": int(sales["quantity"].sum()),
        "share_units_kept": round(float(daily["units"].sum() / sales["quantity"].sum()), 4),
    }
    return daily, report


def check_daily(sales: pd.DataFrame, daily: pd.DataFrame, min_selling_days: int) -> None:
    """Fail loudly if the daily table breaks a rule above (run before saving it)."""
    calendar = trading_calendar(sales)
    kept = sales[sales["stock_code"].isin(daily["stock_code"].unique())]
    assert set(daily["date"]) <= set(calendar), "a row falls on a closed day"
    assert not daily.duplicated(["stock_code", "date"]).any(), "duplicate product/day rows"
    assert daily["units"].sum() == kept["quantity"].sum(), "units lost or invented"
    assert daily["price"].notna().all(), "missing price"
    assert (daily["units"] >= 0).all()
    span = daily.groupby("stock_code")["date"].agg(["min", "max", "size"])
    sold = daily[daily["units"] > 0].groupby("stock_code")["date"].agg(["min", "max", "size"])
    assert (span["min"] == sold["min"]).all() and (span["max"] == sold["max"]).all(), (
        "zeros outside first/last sale"
    )
    assert (sold["size"] >= min_selling_days).all()
    # One row per trading day inside each product's life (no gaps).
    pos = pd.Series(range(len(calendar)), index=calendar)
    expected = span["max"].map(pos) - span["min"].map(pos) + 1
    assert (expected == span["size"]).all(), "missing trading days inside a product's life"
