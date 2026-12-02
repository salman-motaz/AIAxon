# Training plan — demand forecasting (handoff)

Read `docs/intent.md` first (project goals, decisions, how to work with us). This file is the plan for the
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
| 4 | Features → `data/processed/features.csv.gz`, `features_report.json` (`aiaxon_ml/features.py`, `run_features.py`) | Claude | Done (2026-12-01) |
| 5 | Time-based split → `split_report.json` (`aiaxon_ml/split.py`, `run_split.py`) | Claude | Done (2026-12-01) |
| 6 | Baselines + WAPE → `baselines_valid.json` (`aiaxon_ml/baselines.py`, `evaluate.py`, `run_baselines.py`) | Claude | Done on validation (2026-12-01) |
| 7 | HistGradientBoostingRegressor + WAPE vs baselines → `model_selection.json`, `model_test.json`, `reports/figures/` (`aiaxon_ml/model.py`, `run_model.py`) | Claude | Done (2026-12-01); **test used once** |
| 8 | Repeat on REES46 jewelry store data → `data/processed/jewelry/`, `reports/figures/jewelry/` (`aiaxon_ml/jewelry.py`, `run_jewelry.py`, `run_model.py --dataset jewelry`) | Claude | Done (2026-12-01); **test used once** |
| 9 | Rolling-origin backtest, 8 × 28 trading days before validation → `backtest.json`, `backtest_forecasts.csv.gz`, `reports/figures[/jewelry]/backtest_wape.png` (`aiaxon_ml/backtest.py`, `run_backtest.py [--dataset jewelry]`) | Claude | Done (2026-12-02); validation and test **not** touched |
| 10 | Choose the model on the backtest: lowest pooled 28-day WAPE with \|bias\| ≤ 5 % → `backtest_selection.json`; checked once on validation → `backtest_confirm.json` (`run_backtest.py --select`, `--confirm`) | Claude | Done (2026-12-02); validation used once for the confirm |

Working mode (from `docs/intent.md` §14, decided 2026-12-02): **Claude writes all the ML** (data, features,
models, evaluation) with a short explanation per file; the team reviews it in pull requests and must be able
to defend every line. Explain new concepts simply; talk to us in Arabic.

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

## Step 4 — result and decisions (verified 2026-12-01)

- 929,247 rows × 19 features (+ `stock_code, date, t, units`). `t` = position of the day in the shop's
  trading calendar. `train_end` = 2011-10-05 (everything before the last 28 + 28 trading days).
- **Decision: lags are in trading days, not calendar days.** The test window is 28 *trading* days
  (~33 calendar days, more over Christmas), so a 28-calendar-day lag would reach into the window being
  forecast. Lags 28/35/42/56 and the rolling windows therefore count trading days; only the yearly lag
  is 364 calendar days (same weekday, always far in the past). Consequence for step 6: the seasonal
  naive baseline must also be `units_lag_28` (28 trading days back), not "28 calendar days", or the
  baseline gets an unfair look into the future.
- **Decision: no same-day price.** The price paid on a day falls when big wholesale orders come in
  (Spearman −0.37 between relative price and relative volume), so it would leak the target. All price
  features use the last price known at the origin (t − 28): `price_at_origin`, `price_ratio`
  (÷ the product's median price in training), `price_change_28` (vs t − 56).
- `days_since_first_sale` is counted to the origin, not the target day (negative = not launched yet).
- `first_day_after_closure` flags the first trading day after any non-Saturday closure: all UK bank
  holidays and the Christmas break (11 days in the data).
- Missing values stay NaN (HistGradientBoosting handles them): e.g. `units_lag_364d` is missing for
  58 % of rows (no previous year), short lags for 6–11 % (start of a product's life).
- `run_features.py` checks before saving: (1) lags and rolling means equal a slow direct recomputation
  for 300 random rows; (2) **leakage test** — every value after an origin day is scrambled, the table is
  rebuilt, and the features of the next 28 trading days must be identical (45,975 rows checked).
- Known small leaks to mention in the report: a row exists only between a product's first and last
  sale (step 3 rule), so the row itself says "this product is still on sale"; `product_mean_units` on
  training rows includes that row's own target. Neither touches validation or test features.

## Step 5 — result (verified 2026-12-01)

| Window | Dates | Trading days | Rows | Products | Units | Zeros |
|---|---|---|---|---|---|---|
| train | 2009-12-01 → 2011-10-05 | 548 | 841,325 | 1,852 | 8,012,428 | 55.7 % |
| valid | 2011-10-06 → 2011-11-07 | 28 | 45,975 | 1,662 | 527,961 | 48.9 % |
| test | 2011-11-08 → 2011-12-09 | 28 | 41,947 | 1,607 | 654,689 | 33.9 % |

- Split on `t` (trading-day index); train ends exactly on step 4's `train_end`, so product statistics
  never saw validation or test. Every validation/test product also has training rows.
- The three parts are not saved: steps 6–7 call `time_split(load_features(path))` from
  `aiaxon_ml/split.py`, so there is one source of truth.
- `run_split.py` checks: no rows lost, no overlap, 28 + 28 trading days, test is the last window,
  train ends on `train_end`.
- **Note for the report:** test is the pre-Christmas peak (≈ 24 % more units than validation, far
  fewer zeros). Accuracy on it is accuracy in the busiest, hardest period, not a typical month. Last
  year's peak is in train, so the yearly lag and `days_to_christmas` can help.
- Rule: tune and compare models on **validation only**; run on test **once** at the end.

## Step 6 — result on VALIDATION (verified 2026-12-01; test not scored yet)

| Baseline | WAPE daily | WAPE 28-day total | Bias |
|---|---|---|---|
| seasonal naive (`units_lag_28`) | 135.3 % | 50.9 % | −3.6 % |
| mean of last 28 days (`units_roll_mean_28`) | **104.2 %** | 51.2 % | −17.0 % |

Fast movers (926 products, 86 % of units): daily 134.8 % / 102.0 %, 28-day total 48.4 % / 48.6 %.
Slow movers (926): daily 138.3 % / 117.8 %, 28-day total 65.8 % / 66.6 %, bias −27 % / −40 %.

- **Two WAPEs.** Daily = per product per day (strict). 28-day total = per product on the sum of the
  window, which is what reorder quantity and stock-out date use; day-to-day timing errors cancel there.
  Report both.
- **Why daily WAPE is above 100 %:** checked, not a bug. Median daily sales are 1 unit, the 99.9th
  percentile 529, max 4,848; the top 1 % of rows cause 24–28 % of all absolute error (wholesale spikes).
- Both baselines under-forecast slow movers and the pre-Christmas ramp (negative bias).
- Fast/slow = product's mean daily units in **train** vs the median product (`evaluate.movers`).
- Fallback when a lag is missing: the product's training mean (0 % of rows for seasonal naive,
  0.01 % for mean 28).
- `run_baselines.py` checks the metric functions on hand-computed examples first.
- **The bar for step 7:** beat 104.2 % daily and 50.9 % 28-day total on validation, with bias closer to 0.
  Test numbers come once, at the end: `python run_baselines.py --test`.

## Step 7 — result (verified 2026-12-01)

**Selection (validation only).** 6 configurations × 8 tree counts = 48 candidates, all
`HistGradientBoostingRegressor(loss="poisson")`, early stopping off (its random hold-out would mix past
and future). Two picks were fixed **before** the test window was touched:
- **HGB best WAPE**: 600 trees, 31 leaves, min 100 samples/leaf, training target capped per product at
  its 95th percentile. Validation: daily 100.5 %, 28-day 49.1 %, bias −20.5 %.
- **HGB unbiased** (best WAPE with |bias| ≤ 5 %): 200 trees, cap at 99th percentile. Validation: daily
  110.9 %, 28-day 54.5 %, bias +0.7 %.
- Why two: on intermittent data WAPE rewards forecasting low (capping spikes lowers the mean). A
  forecast 20 % low means stock-outs, so the honest alternative is reported next to the winner.

**Test (last 28 trading days, 2011-11-08 → 2011-12-09; models refit on train + validation; run once).**

| Method | WAPE daily | WAPE 28-day total | Bias |
|---|---|---|---|
| seasonal naive | 111.8 % | **43.2 %** | −22.8 % |
| mean 28 | 89.1 % | 46.3 % | −23.9 % |
| HGB best WAPE | **86.2 %** | 45.7 % | −29.4 % |
| HGB unbiased | 92.6 % | 47.6 % | **−13.4 %** |

Fast movers: HGB best WAPE 83.7 % daily / 42.6 % 28-day. Slow movers: 101.1 % / 63.6 %, bias −51 %.
Figures: `reports/figures/test_wape.png`, `reports/figures/test_top4_products.png`.

**What this means (write it this way in the report):**
- The model beats both baselines on daily WAPE (86.2 % vs 89.1 % and 111.8 %), but only by 3 points.
  On the 28-day total, the number reorder decisions use, the plain seasonal naive is best (43.2 %).
  The model does **not** clearly beat a simple method on this data.
- Every method under-forecasts the pre-Christmas peak (bias −13 % to −29 %); the unbiased pick is the
  least wrong. Slow movers are under-forecast by about half.
- Permutation importance (validation): the product's training mean dominates (+21.6 points of WAPE
  when shuffled); then day of week (+1.5), 28-day volatility (+1.5), price ratio (+0.5). Single lags
  and rolling means add almost nothing at a 28-day horizon: daily wholesale orders are close to random
  a month ahead.
- **The test window is spent.** Any change made now must be judged on a new window, e.g. a
  rolling-origin backtest over several 28-day windows earlier in 2011, not by re-running `--test`.

**Ideas to improve (not done):** rolling-origin backtest instead of one window; forecast weekly totals
instead of days; peak-season features (last year's November-December growth per product); bias
correction learned on validation; Tweedie loss; one model with shorter lags for the first days of
the horizon.

## Step 8 — second store: REES46 jewelry (verified 2026-12-01)

Same code and rules as steps 2–7 (only the loader `aiaxon_ml/jewelry.py` is new); every check,
including the leakage test, passed.

**Data.** Kaggle "eCommerce purchase history from jewelry store" (REES46), downloaded 2026-12-01 to
`data/raw/rees46_jewelry/` (git-ignored); licence not checked. 95,911 lines → 87,918 after cleaning:
2,589 exact duplicates dropped; 5,199 lines of products that never have a price dropped; partial last day
(2021-12-01) dropped. Customer fields are not loaded. **Assumptions:** shop time zone Europe/Moscow;
identical lines are logging duplicates, not 2 units.

**How it differs from Online Retail II:** sells 7 days a week (1,082 of 1,096 days); demand grew about
10× in 3 years with a sharp Black Friday / December peak; products sell rarely. With the same cut-off
(≥ 100 selling days) only **55 of 8,271 products** remain, covering **12 % of units**; 86 % of rows are
zeros. Validation has only 432 units, so its numbers are noisy.

| Method | Validation daily / 28-day / bias | **Test** daily / 28-day / bias |
|---|---|---|
| seasonal naive | 172.7 % / 67.1 % / +23 % | 102.3 % / 73.0 % / −70 % |
| mean 28 | 184.8 % / 81.0 % / +59 % | 100.7 % / 73.3 % / −68 % |
| HGB best WAPE (cap 95 %) | **137.4 %** / 51.6 % / −30 % | **100.0 %** / 78.8 % / −79 % |
| HGB unbiased (no cap, 100 trees) | 150.9 % / **48.0 %** / −5 % | 100.5 % / 74.2 % / −73 % |

Test = 2021-11-03 → 2021-11-30: units tripled vs validation (1,378 vs 432). Figures:
`reports/figures/jewelry/`.

**What this means (write it this way in the report):**
- On validation the model clearly beats both baselines (daily 137 % vs 173 %; 28-day 48 % vs 67 %).
- On test, **no method works**: all forecast 68–79 % too low, and a daily WAPE of 100 % is what
  forecasting **zero** every day scores. A demand jump of 3× in one month (Black Friday 2021) is not in
  any feature known 28 days earlier; last year's peak was much smaller in absolute terms.
- **Generalisation finding:** the method transfers (same code, all checks pass, beats baselines on
  validation), but a 28-day-ahead daily model cannot anticipate a promotion-driven surge. In the
  product this is exactly where the merchant's own plan (promotions calendar, A1 promo uplift) must
  enter as a feature, and where a forecast must show its uncertainty instead of a single number.
- **Reference point for both stores:** forecasting 0 every day gives WAPE = 100 % and bias = −100 %.
  On Online Retail II the model (86.2 %) is better than that; on the jewelry test it is not.

## Step 9 — rolling-origin backtest (verified 2026-12-02)

**Why.** Steps 6–8 scored each method on one validation and one test window: one month decides the
winner, and the test window is now spent. The backtest stands at 8 past dates, forecasts the next 28
trading days from what was known then, and compares with what sold. **From now on this is the judge
for any model change**; validation and test are not re-scored.

**How (same rules as steps 4–7, per fold).** 8 back-to-back windows of 28 trading days, all before
the validation window. Train = every row before the window. Features are rebuilt per fold with that
fold's train end, so `product_mean_units` and `price_ratio` never see the window (reusing the step-4
table would leak: its statistics run to 2011-10-05). The step-4 leakage test runs at every fold's
origin and passed for all 16 folds. Products launched inside a window (no history) are dropped from it
and counted: at most 48 products / 28,562 units in one Online Retail fold, none in jewelry. Every fold
has ≥ 365 days of history. The two model configs come from step 7 and are **not re-tuned**.
**Caveat:** they were chosen on the validation window, which is after every fold; this is mildly
optimistic for the model. The claim is "one fixed configuration, scored on 8 earlier windows".

**Pooled over 8 folds** (WAPE = all errors ÷ all units over the 8 windows; 28-day total per product
per fold):

| Method | Online Retail II daily / 28-day / bias | Jewelry daily / 28-day / bias |
|---|---|---|
| seasonal naive | 146.7 % / 57.8 % / +2.5 % | 151.4 % / 52.7 % / −1.1 % |
| mean 28 | 126.6 % / 62.1 % / +8.9 % | 139.5 % / 53.4 % / −4.8 % |
| HGB best WAPE | **110.0 %** / **49.7 %** / −12.7 % | **125.8 %** / 52.1 % / −35.8 % |
| HGB unbiased | 119.7 % / 53.0 % / +5.2 % | 133.3 % / **43.9 %** / −16.5 % |

**Folds won** (model better than the baseline in that window, out of 8):

| | OR daily | OR 28-day | Jewelry daily | Jewelry 28-day |
|---|---|---|---|---|
| HGB best WAPE vs seasonal naive | 8 | 8 | 8 | 4 |
| HGB best WAPE vs mean 28 | 8 | 7 | 7 | 5 |
| HGB unbiased vs seasonal naive | 8 | 7 | 8 | 7 |
| HGB unbiased vs mean 28 | 4 | 7 | 6 | 8 |

Online Retail per fold: fold 1 (2011-01-10, right after the Christmas break) is the worst window for
every method, because both baselines look back into the December peak (mean 28: 140 % on the 28-day
total, model 68 %). Excluding it, the model still wins every fold on daily WAPE against both baselines.
Jewelry has only ~460–830 units per fold across 55 products, so its per-fold numbers are noisy.
Figures: `reports/figures/backtest_wape.png`, `reports/figures/jewelry/backtest_wape.png`.

**What this means (write it this way in the report):**
- Over 8 windows the model beats both simple methods clearly and consistently, which the single test
  window (step 7) could not show. On Online Retail II: 28-day total WAPE 49.7 % vs 57.8 % (seasonal
  naive) and 62.1 % (mean 28), better in 8 of 8 and 7 of 8 windows.
- The single test window was the pre-Christmas peak, where every method under-forecasts. The backtest
  covers January–October; it does **not** contain a peak month, so it says nothing new about peaks.
- **On both stores the "best WAPE" pick forecasts low** (−12.7 % and −35.8 %). On the 28-day total,
  the number reorder decisions use, the unbiased pick is as good or better on jewelry (43.9 % vs
  52.1 %) and close on Online Retail (53.0 % vs 49.7 %). Choosing a model on daily WAPE alone rewards
  forecasting low, which in the product means stock-outs.

## Step 10 — choose the model on 28-day WAPE (verified 2026-12-02)

**Decision (team, 2026-12-02):** the model is chosen on the **28-day-total WAPE**, not daily WAPE.
Reorder quantity and stock-out date use the sum over the horizon. Daily WAPE rewards forecasting low
(step 9: the daily-WAPE pick was 13–36 % low on both stores), and a low forecast means stock-outs.

**Rule:** lowest 28-day WAPE pooled over the 8 backtest folds, among candidates with pooled
|bias| ≤ 5 %; if none qualifies, the smallest |bias|. Same 48 candidates as step 7 (now in
`aiaxon_ml/model.py`: `CANDIDATES`, `ITER_GRID`, `MAX_ABS_BIAS`). Chosen on the **folds**, not on
validation, so one month does not decide. Then scored **once** on the validation window, which was
not used to choose it. `run_model.py --select` (step 7) is unchanged and stays as the record of step 7.

**Chosen:**
- Online Retail II: 600 trees, 31 leaves, min 100/leaf, target capped at the product's 99th
  percentile. 4 of 48 candidates met the bias rule.
- Jewelry: 150 trees, 15 leaves, min 50/leaf, no cap. **No candidate met the bias rule** (every one
  forecasts ≥ 9.5 % low over the folds), so the smallest |bias| was taken. Likely cause: demand grew
  about 10× in 3 years, and a model trained on the past keeps lagging a growing store.

**Backtest (8 folds, pooled; the folds were used to choose, so these are selection scores):**

| | OR daily / 28-day / bias | Folds won on 28-day vs SN / mean 28 | Jewelry daily / 28-day / bias | Folds won on 28-day vs SN / mean 28 |
|---|---|---|---|---|
| seasonal naive | 146.7 % / 57.8 % / +2.5 % | | 151.4 % / 52.7 % / −1.1 % | |
| mean 28 | 126.6 % / 62.1 % / +8.9 % | | 139.5 % / 53.4 % / −4.8 % | |
| **chosen** | 119.0 % / **52.2 %** / +3.7 % | 7 / 7 | 136.8 % / **45.3 %** / −9.5 % | 7 / 7 |
| step-7 best daily WAPE (for reference) | 110.0 % / 49.7 % / −12.7 % | | 125.8 % / 52.1 % / −35.8 % | |

**Confirm on validation (run once; the step-7 configs were chosen on this window, so their numbers
here are optimistic):**

| | OR daily / 28-day / bias | Jewelry daily / 28-day / bias |
|---|---|---|
| seasonal naive | 135.3 % / **50.9 %** / −3.6 % | 172.7 % / 67.1 % / +23.2 % |
| mean 28 | 104.2 % / 51.2 % / −17.0 % | 184.8 % / 81.0 % / +58.9 % |
| **chosen** | 111.2 % / 53.5 % / **+1.7 %** | 161.7 % / **53.7 %** / +13.6 % |

**What this means (write it this way in the report):**
- Over 8 windows the chosen model beats both simple methods on the 28-day total in 7 of 8 windows on
  both stores, while staying close to unbiased on Online Retail (+3.7 %).
- On the one confirmation window it does **not** beat the baselines on Online Retail's 28-day total
  (53.5 % vs 50.9 % / 51.2 %), but it is the only method there that is not forecasting low (+1.7 %
  vs −3.6 % / −17.0 %). On jewelry it beats both clearly (53.7 % vs 67.1 % / 81.0 %; only 432 units).
- The price of being unbiased: on Online Retail the pooled 28-day WAPE is 52.2 % instead of 49.7 %
  for the low-forecasting pick. We accept this on purpose: a forecast 13 % low means stock-outs.
- On a fast-growing store (jewelry) no configuration of this model is unbiased; it needs a trend
  feature or a bias correction (next steps).

## Overall conclusion of steps 1–8 (for the report)

1. The pipeline is leakage-tested and reproducible on two very different stores with the same code.
2. On Online Retail II the HGB model beats both baselines on daily WAPE (86.2 % vs 89.1 % / 111.8 %),
   but not on the 28-day total, where seasonal naive is best (43.2 %). The gain is small.
3. On the jewelry store the model wins clearly on validation but fails with every other method on a
   Black-Friday test month.
4. All methods under-forecast peaks. For stock decisions, under-forecasting means stock-outs, so bias
   must be reported next to WAPE, and a model must not be chosen on WAPE alone.
5. Next methodological steps: ~~rolling-origin backtest over several windows~~ (done, step 9); weekly targets;
   promotions/peak features; prediction intervals (e.g. quantile loss) so the product can show a range.

## Steps 5–7 — guidance for the team

- **Split by time, never randomly.** Test = last 28 trading days; validation = the 28 before; train =
  everything before. Random splits leak the future and inflate accuracy.
- **Baselines first:** (a) seasonal naive = the value 28 *trading* days earlier (`units_lag_28`, see step 4);
  (b) mean of the last 28 days. A model that does not beat both is not useful.
- **Model:** `HistGradientBoostingRegressor(loss="poisson")` (counts, never negative).
- **Metric:** WAPE = Σ|actual − forecast| ÷ Σ actual, daily and on the 28-day total per product, overall
  and for fast vs slow movers; also report bias (Σ forecast ÷ Σ actual − 1). Code: `aiaxon_ml/evaluate.py`.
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
- Repo: the folder is `~/AIAxon` and `origin` is `salman-motaz/AIAxon` (renamed from `~/growth-copilot`
  on 2026-12-02). Ask before pushing to `main` or changing remotes.
