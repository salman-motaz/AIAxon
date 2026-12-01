# Training plan — demand forecasting (handoff)

Read `intent.md` first (project goals, decisions, how to work with us). This file is the plan for the
first ML model and the exact state of the work. Update the **Status** table when a step is done.

## What the model is for

One question: **how many units of each product will sell on each of the next 28 days?**
It feeds: stock-out date, supplier reorder quantity, which products to advertise (scale best-sellers
with stock, don't advertise items about to sell out, clearance ads for slow movers), promo uplift
(actual − forecast), cash-flow forecast, seasonal preparation, and the what-if simulator.

- In production: one model **per store**, trained on that store's own data.
- Here: public data (Online Retail II) is used only to **develop the method and measure accuracy** for
  the report. It is not the production model.
- The LLM is never trained and never produces numbers.

## Status

| Step | What | Who | State |
|---|---|---|---|
| 1 | Data: Online Retail II (UCI, CC BY 4.0) in `data/raw/` | Claude | Done |
| 2 | Clean → `data/processed/sales_clean.csv.gz`, `returns.csv.gz`, `cleaning_report.json` | Claude | Done |
| 3 | Daily table → `data/processed/daily.csv.gz`, `daily_report.json` (`aiaxon_ml/daily.py`, `run_daily.py`) | Claude | Done (2026-12-01) |
| 4 | Features | Claude | **Next** |
| 5 | Time-based split | Team (Claude reviews) | Pending |
| 6 | Baselines + WAPE | Team (Claude reviews) | Pending |
| 7 | HistGradientBoostingRegressor + WAPE vs baselines | Team (Claude reviews) | Pending |
| 8 | Repeat on REES46 jewelry store data (generalisation) | Team | Later |

Working mode (from `intent.md`): Claude writes steps 3–4 (data plumbing) with a short explanation per
file; the team writes 5–7 and Claude reviews. Explain new concepts simply; talk to us in Arabic.

## Facts about the data (verified 2026-12-01)

- Step 2 result: 1,067,371 raw lines → 996,987 clean sale lines; 4,699 products;
  2009-12-01 → 2011-12-09; 604 selling days. Cleaning logic: `aiaxon_ml/clean.py`.
- Each cancellation removes exactly one earlier identical sale (fixed a bug that removed ~3,000 too many).
- **The shop never sells on Saturdays** (1 Saturday with sales in two years) and is **closed on UK bank
  holidays and over Christmas** (e.g. 24 Dec – 3 Jan).
- Products by number of selling days: ≥30 days: 3,274 · ≥100: 1,852 · ≥300: 448.
- UK online gift retailer, many wholesale customers; very spiky orders (a few lines of 10,000+ units).
- **No inventory data**, so stock-out days cannot be identified in this dataset.

## Step 3 — result (verified 2026-12-01)

- 604 trading days (2009-12-01 → 2011-12-09). The one Saturday with sales (2009-12-05, 30 invoices) is a
  real trading day and stays in the calendar.
- Cut-off: ≥ 100 selling days → **1,852 of 4,699 products kept**, covering **85.3 % of all units**
  (9,195,078 of 10,782,758).
- **929,247 rows**; **54.4 % are zeros** (real zero demand on open days inside a product's life).
  Rows per product: 106–604, median 588.
- Columns: `stock_code, date, units, price, price_carried` (`price_carried` = no sale that day, price
  carried forward).
- `run_daily.py` checks every rule before saving: no row on a closed day, no duplicate product/day,
  total units equal the input for kept products, no missing price, no zeros outside first/last sale,
  no missing trading day inside a product's life.

## Step 3 — daily table (rules)

1. Build a **trading-day calendar**: days on which the shop sold anything. Do **not** fill closed days
   (Saturdays, holidays) with zeros: a closed day is not zero demand.
2. Aggregate per `stock_code` per date: units = sum of quantity; price = median unit price that day.
3. For each product, fill **zeros only between its first and its last sale** (not before launch, not after
   it was discontinued). Zero on an open day inside that window = real zero demand.
4. Keep products with enough history to learn from (start with ≥ 100 selling days; record the cut-off).
5. Price on zero-sale days: carry the last known price forward (it is the price the customer saw).
6. Save to `data/processed/daily.csv.gz` with a short report (products kept, rows, share of zeros).

## Step 4 — features (no leakage)

Use a **direct 28-day-horizon** design: every feature must be known 28 days before the target day, so
one model can predict any of the next 28 days without feeding its own predictions back in.

- Lags of units: 28, 35, 42, 56, 364 days (in trading-day-aware terms; shift on the calendar, not rows).
- Rolling mean / std of units over 7 and 28 days, computed on the series **shifted by 28**.
- Calendar: day of week, month, week of year, days to Christmas, is-first-trading-day-after-closure.
- Price: price, price ÷ product's median price, price change vs 28 days earlier.
- Product: days since first sale, mean demand level (from training period only).

## Steps 5–7 — guidance for the team

- **Split by time, never randomly.** Test = last 28 trading days; validation = the 28 before; train =
  everything before. Random splits leak the future and inflate accuracy.
- **Baselines first:** (a) seasonal naive = the value 28 days earlier (same weekday);
  (b) mean of the last 28 days. A model that does not beat both is not useful.
- **Model:** `HistGradientBoostingRegressor(loss="poisson")` (counts, never negative).
- **Metric:** WAPE = Σ|actual − forecast| ÷ Σ actual, overall and for fast vs slow movers; also report
  bias (Σ forecast ÷ Σ actual − 1).
- **For the report:** table of WAPE (baselines vs model), a few product plots, and the limitations below.

## Known limitations (write them in the report)

- No stock data: zero sales may hide stock-outs (censored demand). In the product, inventory snapshots
  will mark stock-out days and exclude them from training; here this cannot be done.
- Wholesale spikes: one 10,000-unit order distorts a product's series; consider capping per-line
  quantity for training and say so.
- One UK retailer: accuracy here does not guarantee accuracy for every store; step 8 checks a second dataset.

## Environment

- Run everything from `ml/`. `data/` is git-ignored.
- On the Mac, create the venv inside the project (the old one in `~/Desktop/ml` is obsolete and can be
  deleted; it is in an iCloud folder that is full):
  `cd ml && python3 -m venv .venv && source .venv/bin/activate && pip install pandas scikit-learn matplotlib jupyter openpyxl`
- Repo: the folder is `~/growth-copilot` and points to `SalmanNairoukh/growth-copilot`; the official repo
  is `salman-motaz/AIAxon` (see `intent.md`). Ask before pushing or changing remotes.
