# Demand forecast — training plan and status

The forecast predicts how many units of each product will sell in the next 28 days.
It feeds decision types 1, 4 and 5 (intent §6). Rules from intent §9.1:
one model per store on that store's own data, `HistGradientBoostingRegressor` (Poisson),
compared against simple methods, measured with **WAPE**, split by time, 28 days ahead.

## Status

| Step | What | Status |
|---|---|---|
| S-2.1 | Daily sales per product, closed days and likely stock-outs marked | ✅ done |
| S-2.2 | Simple methods + WAPE + time split: the yardstick | ✅ done: [results/simple_methods.md](results/simple_methods.md) |
| S-2.3 | The model, compared with the simple methods | ✅ done: [results/model.md](results/model.md) |
| S-2.4 | Forecast as a background job per store | ✅ done: `app/forecast/job.py` |

## Data

**Online Retail II** (UCI, CC BY 4.0): every sale line of one UK online gift shop,
1 Dec 2009 – 9 Dec 2011. Chosen from the three datasets in intent §9.1 because it is
one online store with two years of history (so "last season" can be measured), and it
downloads without an account. Development and measurement only, never shown as a real store.

- Download: `make dataset` → `ml/data/` (not committed).
- Cleaning: `backend/scripts/online_retail.py` (tested). Real products only; stock fixes
  dropped; an order cancelled in full by the same customer within 30 days never happened
  (the two largest "sales", 80,995 and 74,215 units, were cancelled the same day); other
  cancellations are returns on their own day. The second sheet repeats 1–9 Dec 2010: read once.
- Daily sales: built with the same code as a real store (`app/sales/daily.py`), so closed
  days (Saturdays, Christmas) and likely stock-outs are marked the same way.

## How it is measured

- **Time split:** the last 12 × 28 days (Jan – Dec 2011) are cut into windows. Each window
  is forecast only from the days before it, with the daily sales rebuilt as they were known
  on that day (the stock-out rule checks whether sales came back, so the full data would
  leak the future).
- **Scored:** products that sold at least once before the window, on days with real demand
  (store open, product not `likely_out`). Products with no history are reported, not scored.
- **WAPE** = Σ|sold − forecast| / Σ sold. Two views:
  - *daily*: day by day. Forecasting 0 everywhere scores exactly 100%.
  - *4-week*: each product's 28-day total. This is what an order quantity depends on, so
    it is the main number.
- Code: `app/forecast/simple.py`, `app/forecast/backtest.py` (pure, tested);
  `backend/scripts/backtest_simple.py` runs it (`make backtest`, about 5 minutes).

## S-2.2 results: the yardstick

Over all 12 windows (53,685 product-windows, 4.8 million units):

| Method | WAPE daily | WAPE 4-week |
|---|---:|---:|
| 28-day average | 115.4% | **59.0%** |
| Last season (same days 52 weeks earlier) | 163.6% | 91.8% |

What this says:
- **The 28-day average is the better simple method**, in every window. Last season is worse
  here for three reasons: it copies last year's bulk orders onto the same days, where they
  don't happen again; the year was not like the one before (Jan–Apr 2011 sold 18–29% fewer
  units than Jan–Apr 2010); and the range changed (17% of products were younger than a year
  and fell back to the average).
- The season still matters: units sold more than double from spring (≈ 300k per 4 weeks)
  to Nov–Dec (≈ 690k). The 28-day average follows it only a month late; S-2.3 should catch it.
- **Daily, both are worse than forecasting zero** (above 100%). This shop sells wholesale-like:
  a typical order line is 3 units, but 10% are 24 or more, on days no method can guess.
  Spreading the average over every day misses which day the big order lands.
- **4-week totals are far better** (59%): over four weeks the lumps even out.
- **For S-2.3:** the model is worth using only if it beats **59.0%** (4-week) and **115.4%**
  (daily) on the same windows. If not, we report it and use the 28-day average (plan §risks).
  Result: it did not; see "S-2.3 results" below.

## Found while measuring

- The S-2.1 stock-out rule counted **units**: on this data it marked 12.5% of all days as
  `likely_out`, mostly the 1–2 quiet days between bulk orders. It now counts **orders**
  (a bulk order of 24 is one event): 0.25% of days, mostly long gaps. The dev store, with
  1–2 units per order, is unchanged (still no false marks).

## S-2.3 results: the model

Same 12 windows, products and days as S-2.2 (53,685 product-windows, 4.8 million units),
so the numbers compare directly. Full table: [results/model.md](results/model.md).

| Method | WAPE daily | WAPE 4-week |
|---|---:|---:|
| 28-day average | 115.4% | **59.0%** |
| Last season (same days 52 weeks earlier) | 163.6% | 91.8% |
| Demand model | 118.6% | 59.7% |

**Verdict: the model does not beat the 28-day average.** 4-week: 59.7% against 59.0%,
0.7 points worse. Daily: 118.6% against 115.4%, 3.2 points worse. It is far better than
last season (59.7% against 91.8%), but that was never the bar.

What this says:
- **Window by window (4-week), the model wins 6 of 12 and loses 6.** It wins the windows
  starting 4 Mar, 29 Apr, 27 May, 24 Jun, 19 Aug and 14 Oct. It loses the others.
- **It loses badly at the start:** 7 Jan window 110.6% against 77.9% (32.7 points worse),
  4 Feb window 85.0% against 74.7% (10.3 points worse). There it had only about 13–14 months
  of data to learn from. A real store gives us even less at first (we sync 12 months, intent §7),
  so this is the case that matters most, and it is where the model is weakest.
- **Young products (under 91 days) are where it helps:** 4-week 59.3% → 51.2%, 8.1 points
  better (daily 114.0% → 104.4%, 9.6 points better). Older products: 59.0% → 60.6%,
  1.6 points worse (daily 115.6% → 120.1%, 4.5 points worse).
- **Training time:** 5 to 17 seconds per window, 88 seconds for all 12 (1,119,114 to
  1,312,382 training rows per window). Cheap enough to retrain every day on this dataset;
  not yet timed on a real store.
- The settings are fixed (listed in results/model.md), not tuned on these windows.

### What this means for S-2.4

- The job uses the **28-day average for every store for now**. One switch,
  `USE_MODEL = False`, reason `model_not_better` (plan §4 risk: use the better method).
- The model code stays, tested, behind that switch.
- When the switch is on: the model needs at least 455 days (65 weeks) of store history,
  because it lost badly with 13–14 months. Products with less than 7 days of history use
  the 28-day average. This 7 is a choice, **not measured**.
- The 455 was read off these same test windows (402 and 430 days of history lost, 458 and
  more mostly won). So it is a lead to check on a separate validation period before
  `USE_MODEL` is switched on, not a measured result.
- No more tuning on the 2011 windows. They are the test; tuning on them would make the
  score dishonest.

## S-2.4: the forecast job

The forecast runs as a background job per store (`forecast_store` in `app/worker.py`): every
night at 02:30 UTC for each connected store, and once after a store's first sync. The hourly
catch-up does not retrain. The job writes 28 days per product variant to `mart.forecasts`,
each row with its `method` and `reason`. The rules in `app/forecast/job.py`, in order: under
455 days of store history → the 28-day average (`little_store_history`); `USE_MODEL` is off,
which is the current setting → the 28-day average (`model_not_better`); the model cannot be
trained → the 28-day average (`little_store_history`); a product with under 7 days of history
→ the 28-day average (`little_product_history`); otherwise the model, with no reason. The 7
days is a choice, not measured.

## Decided for S-2.3

- Features: `mean_7`, `mean_28`, `mean_91`, `usable_share_28`, `age_days`, `ly_same`,
  `ly_before`, `store_mean_28`, `store_ly_ratio`, `weekday`, `week_of_year`, `horizon_day`.
- Closed weekdays: the forecast for them is 0.
- Young products, when the model is switched on: the model is better for them (see above),
  so it is not replaced by the average for them, except under 7 days of history.
- Lumpy demand: daily Poisson loss, scored on the 4-week total.
- When the model is switched on: one model per store, retrained daily.

## Open

- How to make the model beat the 28-day average, for example forecast the 4-week total
  directly instead of daily Poisson.
- A validation period separate from the test windows, so tuning is allowed without leaking.
- Price as a feature: left out, because prices in this data vary with order size.
- Use the model for young products only (the lead above), once a validation period exists.
- The 455-day store minimum was read off the 2011 test windows (402 and 430 days lost,
  458+ mostly won). Check it on a separate validation period before `USE_MODEL` is switched on.
- No usable day in the last 28 days: the 28-day average is 0, which means unknown, not zero
  demand. Before type 1 (S-3.2) reads `mart.forecasts`: fall back to a longer period, or mark
  it (a new reason value needs a migration: the CHECK lists the values).
- When `USE_MODEL` is switched on: read the data in one store session, train with no session
  open, write in a second session, and limit how many forecast jobs train at once (training
  holds all CPU cores, about 5 to 17 seconds per store on this dataset).
