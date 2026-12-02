"""Step 2: load and clean the Online Retail II dataset.

Every rule removes rows for one stated reason, and the report counts each one,
so the cleaning can be explained (and defended) line by line.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pandas as pd

COLUMNS = {
    "Invoice": "invoice",
    "StockCode": "stock_code",
    "Description": "description",
    "Quantity": "quantity",
    "InvoiceDate": "invoice_date",
    "Price": "unit_price",
    "Customer ID": "customer_id",
    "Country": "country",
}

# Real products have a 5-digit code, sometimes followed by letters (e.g. 85123A).
# Everything else is a fee or an adjustment: POST, DOT, M, BANK CHARGES, AMAZONFEE, ...
PRODUCT_CODE = re.compile(r"^\d{5}[A-Za-z]{0,2}$")


def load_raw(zip_path: Path, cache_csv: Path) -> pd.DataFrame:
    """Read both Excel sheets (2009-2010, 2010-2011) once, then cache them as CSV.

    Reading the Excel file takes minutes; the CSV cache takes seconds.
    """
    if cache_csv.exists():
        df = pd.read_csv(cache_csv, dtype={"invoice": str, "stock_code": str}, parse_dates=["invoice_date"])
        return df
    with zipfile.ZipFile(zip_path) as z, z.open("online_retail_II.xlsx") as f:
        sheets = pd.read_excel(f, sheet_name=None, dtype={"Invoice": str, "StockCode": str})
    df = pd.concat(sheets.values(), ignore_index=True).rename(columns=COLUMNS)
    cache_csv.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(cache_csv, index=False, compression="gzip")
    return df


def clean(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, int]]:
    """Return (sales, returns, report).

    sales:   real product sales, one row per invoice line.
    returns: cancelled lines (invoice starts with "C"), kept for the returns analysis later.
    report:  how many rows each rule removed.
    """
    report: dict[str, int] = {"rows_in": len(df)}
    df = df.copy()
    df["invoice"] = df["invoice"].astype(str).str.strip()
    df["stock_code"] = df["stock_code"].astype(str).str.strip().str.upper()

    before = len(df)
    df = df.drop_duplicates()
    report["exact_duplicates"] = before - len(df)

    is_return = df["invoice"].str.startswith("C")
    returns = df[is_return].copy()
    df = df[~is_return]
    report["cancellations_moved_to_returns"] = int(is_return.sum())

    before = len(df)
    df = df[df["stock_code"].str.match(PRODUCT_CODE)]
    report["not_a_product_code"] = before - len(df)

    before = len(df)
    df = df[df["quantity"] > 0]
    report["quantity_not_positive"] = before - len(df)

    before = len(df)
    df = df[df["unit_price"] > 0]
    report["price_not_positive"] = before - len(df)

    # A sale that was fully cancelled later is not demand: remove it.
    # Match: same customer, same product, cancelled quantity equals the sold quantity,
    # cancellation after the sale. One cancellation removes exactly ONE sale (the latest
    # one before it), so a repeat customer's other identical orders stay.
    # (Catches the famous 80,995 and 74,215 unit orders.)
    ret = returns.dropna(subset=["customer_id"])
    ret = ret.assign(qty=-ret["quantity"], rid=range(len(ret)))
    ret = ret[["rid", "customer_id", "stock_code", "qty", "invoice_date"]].rename(columns={"invoice_date": "cancel_date"})
    pairs = df.reset_index().merge(
        ret, left_on=["customer_id", "stock_code", "quantity"], right_on=["customer_id", "stock_code", "qty"]
    )
    pairs = pairs[pairs["cancel_date"] >= pairs["invoice_date"]]
    pairs = pairs.sort_values(["cancel_date", "rid", "invoice_date"], ascending=[True, True, False])
    used: set[int] = set()
    for rid, group in pairs.groupby("rid", sort=False):
        for sale_index in group["index"]:
            if sale_index not in used:
                used.add(sale_index)
                break
    df = df.drop(index=list(used))
    report["sales_fully_cancelled_later"] = len(used)

    df["revenue"] = df["quantity"] * df["unit_price"]
    df["date"] = df["invoice_date"].dt.normalize()
    report["rows_out"] = len(df)
    report["products"] = int(df["stock_code"].nunique())
    report["first_day"] = str(df["date"].min().date())
    report["last_day"] = str(df["date"].max().date())
    return df.reset_index(drop=True), returns.reset_index(drop=True), report
