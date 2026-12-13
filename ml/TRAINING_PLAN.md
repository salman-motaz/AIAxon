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
| S-2.3 | The model, compared with the simple methods | to do (Week 10) |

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

## Found while measuring

- The S-2.1 stock-out rule counted **units**: on this data it marked 12.5% of all days as
  `likely_out`, mostly the 1–2 quiet days between bulk orders. It now counts **orders**
  (a bulk order of 24 is one event): 0.25% of days, mostly long gaps. The dev store, with
  1–2 units per order, is unchanged (still no false marks).

## Open for S-2.3

- Features: weekday, week of year, recent sales (7/28/91 days), price, days since launch.
- Known closed weekdays (this shop never trades on Saturday): the forecast for them should be 0.
- Products with little history: start from the 28-day average, or from similar products?
- Lumpy demand: Poisson loss on daily units, or forecast the 4-week total directly?
- One model per store: training time per store, and how often to retrain.
