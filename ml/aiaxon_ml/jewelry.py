"""Step 8: load the REES46 jewelry store data into the same shape as step 2's clean sales.

Source: Kaggle "eCommerce purchase history from jewelry store" (REES46 Marketing Platform),
one line per product in an order, Dec 2018 - Dec 2021. Used only to check that the method
generalises to a second, very different store; it is not production data.

The CSV has no header. Columns, per the dataset page: order time (UTC), order id, product id,
quantity (always 1 here), category id, category code, brand id, price (USD), user id, gender,
colour, metal, gem. Only product, time, quantity and price are kept: we do not need customer
fields (no customer personal data, intent.md rule 8).

Rules, each counted in the report:
- Exact duplicate lines (same order, product, second) are dropped, as in step 2. They could be
  2 units bought at once, but quantity is always 1 and the timestamp is identical, so a logging
  duplicate is more likely; this is an assumption.
- Business day = the shop's local day. ASSUMPTION: the shop is in Moscow (REES46 is a Russian
  platform), so UTC times are converted to Europe/Moscow before taking the date.
- The last day is dropped when the export ends before the end of that day (a partial day looks
  like low demand).
- Lines without a price get the product's median price from its other lines; products with no
  price at all are dropped.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pandas as pd

COLUMNS = [
    "event_time", "order_id", "product_id", "quantity", "category_id", "category_code",
    "brand_id", "price", "user_id", "gender", "color", "metal", "gem",
]
SHOP_TIMEZONE = "Europe/Moscow"


def load_jewelry(zip_path: Path) -> tuple[pd.DataFrame, dict[str, object]]:
    """Return (sales, report). sales has stock_code, invoice, date, quantity, unit_price."""
    with zipfile.ZipFile(zip_path) as z, z.open("jewelry.csv") as f:
        raw = pd.read_csv(
            f, header=None, names=COLUMNS, usecols=["event_time", "order_id", "product_id", "quantity", "price"],
            dtype={"order_id": str, "product_id": str},
        )
    report: dict[str, object] = {"rows_in": len(raw)}

    before = len(raw)
    df = raw.drop_duplicates()
    report["exact_duplicates"] = before - len(df)

    ts = pd.to_datetime(df["event_time"].str.replace(" UTC", "", regex=False)).dt.tz_localize("UTC")
    local = ts.dt.tz_convert(SHOP_TIMEZONE)
    df = df.assign(date=local.dt.tz_localize(None).dt.normalize())

    last_day = df["date"].max()
    last_local_time = local.max().tz_localize(None)
    if last_local_time < last_day + pd.Timedelta(hours=23):
        report["partial_last_day_dropped"] = str(last_day.date())
        report["rows_on_partial_last_day"] = int((df["date"] == last_day).sum())
        df = df[df["date"] < last_day]

    report["rows_without_price"] = int(df["price"].isna().sum())
    df = df.assign(price=df["price"].fillna(df.groupby("product_id")["price"].transform("median")))
    before = len(df)
    df = df[df["price"].notna()]
    report["rows_dropped_no_price_for_product"] = before - len(df)

    sales = pd.DataFrame({
        "stock_code": df["product_id"].to_numpy(),
        "invoice": df["order_id"].to_numpy(),
        "date": df["date"].to_numpy(),
        "quantity": df["quantity"].astype("int64").to_numpy(),
        "unit_price": df["price"].astype(float).to_numpy(),
    })
    report.update({
        "rows_out": len(sales),
        "products": int(sales["stock_code"].nunique()),
        "first_day": str(sales["date"].min().date()),
        "last_day": str(sales["date"].max().date()),
        "selling_days": int(sales["date"].nunique()),
    })
    return sales, report
