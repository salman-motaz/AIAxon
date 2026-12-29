# Phases 5 and 6 — proof + extras — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Read
> `docs/prototype/plans/00-architecture.md` first.

**Spec:** intent §6 type 5, §6.1 ideas 1–3, §9 (proof), §11 ads stage 1; plan Phase 5 (S-5.2, S-5.3, M-5.4, M-5.5;
B-5.1 guides only; B-5.6 and B-5.7 skipped — the team's) and Phase 6 (M-6.1, S-6.2, B-6.4; B-6.3 skipped).
**Honesty rule:** every result file says which data it ran on. Public data (Online Retail II) is never called a store.
The dev-store Shopify data is not reachable from here (no dev-store keys in `.env`): say so, never invent results.

## Review focus
1. A store with < 1 year of history: type 5 learns nothing and says so (never a made-up uplift).
2. A product whose season starts in December and ends in February (wraps the year end).
3. A discount's "real impact" when the product was out of stock during the discount: impact unknown, not negative.
4. A supplier price rise on a product with no earlier cost: no alert (nothing to compare).
5. Fake ad data must never be shown as real: every screen row says "fake data" while the Meta adapter is the fake.

### Task 5.1 (S-5.2): each store's own seasons (type 5)

Migration `0021_store_seasons.py` (`mart.store_seasons(store_id, product_id, season_start_month, season_end_month, uplift numeric(6,2),
months_of_history, made_on)`, RLS). Pure `backend/app/seasons/learn.py`: `learn_season(monthly_units: Sequence[tuple[date, int]]) -> LearnedSeason | None`:
needs ≥ 12 full months; seasonal index = month mean / overall month mean; season months = contiguous run (wrapping Dec→Jan allowed) of
index ≥ 1.5 (Claude's call); uplift = mean index of those months (2 places); None if no such run or < 12 months. Hand-number tests:
12 months of 10 units with Nov–Feb at 30 → overall mean = (8×10 + 4×30)/12 = 16.67; index 30/16.67 = 1.8 ≥ 1.5 → season Nov–Feb,
uplift 1.80; flat 10s → None; 11 months → None. Job `learn_seasons_store` (nightly after the forecast). The reorder guard uses the learned
end month when it exists (it overrides the general calendar for that product, Claude's call) — test it in the guard tests.
Script `scripts/learn_seasons_dataset.py` + `make seasons-dataset` runs learn_season on Online Retail II top products → `ml/results/store_seasons.md`
(public data, said clearly).

### Task 5.2 (S-5.3 + M-5.5): backtest of the reorder decisions, scenario-test report

- `scripts/backtest_decisions.py` + `make backtest-decisions`: on Online Retail II, at each of the last 6 four-week origins, for each product with
  ≥ 1 year of history, imagine stock = 7 days of its 28-day average; run `reorder_plan` (lead 7, cover 14) with and without the guard (season from
  type 5 learned seasons), then compare the order with the units actually sold in the 21 days after. Report: % of orders that ran out, % overstock
  (> 2× actual), mean absolute error of order vs actual, for: no guard / guard / naive "order 21 × average". Output `ml/results/backtest_decisions.md`,
  with the data source and every setting written at the top. It is a simulation (no real stock history in the dataset) — say so.
- `scripts/scenario_report.py` + `make scenarios`: runs every anti-goal and known-answer case through the pure functions (umbrellas end of winter,
  shirts end of summer, out of stock, dead stock, sold at a loss, no purchase cost, a bundle at a loss, an invented number in an explanation,
  a change without approval (API-level: covered by pytest, the report links the test name), store isolation (link the test names)) and writes
  `docs/prototype/evidence/scenarios.md`: scenario · expected · actual · pass/fail. It exits non-zero if any fails. Tests for the script's
  table builder.

### Task 6.1 (M-6.1): products to stop selling · real impact of a past discount

- `stop_selling`: type `profit`, reason `stop_selling` — a product whose **contribution margin** (M-2.4, only where every part is known) is negative
  over the last 90 days with ≥ 5 units sold. Unknown parts → no decision (no guessing). Numbers: `units_sold, revenue, contribution, period_days`.
  Uses `app/profit/contribution.py` through the existing loader. Tests with a hand-calculated order set.
- Discount impact: for every `discount` action that ran ≥ 14 days, `impact = actual units during − baseline` where baseline = usable-day 28-day average
  before the action × usable days during. Pure `app/actions/impact.py`; shown on the Actions screen as "estimate, not a promise". Test: baseline 2/day,
  14 usable days during, actual 40 → +12 units; stock-out on all days → unknown.

### Task 6.2 (S-6.2): supplier price-rise alert · Meta Ads read-only (fake)

- `cost_rise`: type `profit`, reason `cost_rise` when a variant's current cost is ≥ 5% above its previous cost (from `core.variant_costs` history,
  Claude's call 5%) and the change is ≤ 30 days old. Numbers: `old_cost, new_cost, rise_percent, current_price, profit_per_unit`. Tests: 40 → 44 = 10% → decision;
  40 → 41 = 2.5% → none; no previous cost → none.
- Ads stage 1: `backend/app/ads/{__init__,base,fake_meta}.py` — `AdsPlatform` protocol (`campaigns(account) -> list[CampaignStats]`, read-only, spend and
  results per day); `FakeMetaAds` (FAKE, deterministic numbers, flagged `is_fake=True`). Migration `0022_ad_campaign_stats.py`, RLS; a job that copies the
  fake stats when `ADS_PROVIDER=fake_meta`; the Promote screen's before/during table can show the ad spend for the period with a "fake data" badge.
  No real Meta call, no token, no spending (intent §11).

### Task 6.3 (B-6.4 + B-5.1): demo script and guides

`docs/prototype/DEMO.md`: the demo flow on the demo store (decisions → approve → change → undo), with a rehearsal checklist; `docs/prototype/WALKTHROUGH.md`
(owner's tour). B-5.1: `docs/prototype/guides/beta-weekly-check.md` (a template for the weekly check and the issue log). No real installs.
