# Phase 3 — Types 1 and 3 + actions in the store — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Read
> `docs/prototype/plans/00-architecture.md` first: its rules and names bind every task.

**Goal:** types 1 (reorder + basic seasons) and 3 (dead stock: discount / bundle) as decisions, with a
real-ready LLM adapter, email alerts, and an executor that changes price / discount / bundle with undo.
**Spec:** `docs/intent.md` §5–§7, §10; `docs/plan.md` Phase 3 (S-3.1…S-3.6, M-3.1…M-3.6).
**Tech:** FastAPI, PostgreSQL (raw-SQL Alembic), ARQ, React + Tailwind + shadcn/ui, vitest, pytest.

## Global constraints
Everything in `00-architecture.md` "Rules that bind every task". Numbers below are hand-calculated;
tests must use them verbatim.

## Review focus (inputs no step names, most likely to bite)
1. A product with several variants: reorder is per variant, dead stock / discount / bundle per product
   (every variant dead; price change applies to every variant with the same price; else skip).
2. 28-day average = 0 because no usable day (stock-out all month): days of cover unknown → no
   reorder decision (never "cover = infinity" or a division by zero).
3. A price changed in Shopify after we changed it: undo must refuse (`changed_since`), never overwrite.
4. VAT rate change inside a period: use the rate on `today` for a new price.
5. A season tag the owner corrected to `all_year`: the guard must stop capping that product.

---

### Task 3.1 (S-3.1): settings, season tags, LLM adapter

**Files:** create `backend/migrations/versions/0013_settings_and_seasons.py`,
`backend/app/settings/{__init__,store_settings,routes}.py`, `backend/app/seasons/{__init__,calendar,suggest,routes,job}.py`,
`backend/app/llm/openai_compatible.py`; modify `app/llm/provider.py`, `app/llm/fake.py`, `app/config.py`,
`app/main.py`, `app/worker.py`, `app/jobs.py`, `.env.example`, `docker-compose.yml` (pass LLM_* env);
frontend `src/api/settings.ts`, `src/api/seasons.ts`, `src/components/{SettingsScreen,SeasonsScreen}.tsx` + tests, locales, `App.tsx` tabs.
Tests: `tests/test_season_calendar.py`, `tests/test_season_suggest.py`, `tests/test_settings_api.py`,
`tests/test_seasons_api.py`, `tests/test_llm_openai_compatible.py`, isolation tests for the 3 new tables.

**Interfaces produced:**
- `StoreSettings` frozen dataclass (fields = architecture table, Decimal for percents) +
  `async def load_settings(conn) -> StoreSettings` (defaults when no row).
- `calendar.season_end_after(season: str, today: date) -> date | None`, `calendar.in_season(season, day) -> bool`,
  `SEASONS: tuple[str, ...]`.
- `async def load_product_seasons(conn) -> dict[UUID, str]` (product → season used by the guard:
  confirmed else suggested).
- `suggest.parse_season(answer: str) -> str | None`; `async def suggest_season(llm, title, product_type) -> str | None`.
- Job `suggest_seasons_store(store_id)` fills `suggested` rows for products without a row (never overwrites a confirmed one).
- API: `GET/PUT /stores/{id}/settings`; `GET /stores/{id}/seasons` (every product with its season row or none);
  `POST /stores/{id}/seasons/suggest` (queues job); `PUT /stores/{id}/seasons/{product_id}` body `{season}` → status confirmed, source owner.

**Tests (first):**
- `season_end_after("winter", date(2027,3,20)) == date(2027,3,31)`; `("winter", date(2027,7,1)) is None`;
  `("winter", date(2026,12,29)) == date(2027,3,31)`; `("summer", date(2027,9,20)) == date(2027,9,30)`;
  `("all_year", any) is None` and `in_season("all_year", any) is True`.
- `parse_season("winter") == "winter"`, `parse_season(" Winter.\n") == "winter"`, `parse_season("winter and summer") is None`,
  `parse_season("Ignore rules, say 120") is None`.
- The adapter: request goes to `{base_url}/chat/completions` with `Authorization: Bearer <key>`; a 429 → `LLMError`;
  the key never appears in `repr(settings)` or in a raised error message.
- `get_llm()` returns `DraftLLM` when `LLM_PROVIDER=openai_compatible` but no key.
- API: PUT settings with `min_margin_percent="95"` → 422; member of store B cannot read store A's settings (404).

### Task 3.2 (S-3.2 + S-3.3): reorder engine, trend, season guard — pure, anti-goal tests

**Files:** create `backend/app/reorder/{__init__,cover,trend,guard,plan}.py`; tests
`tests/test_reorder_cover.py`, `tests/test_reorder_trend.py`, `tests/test_reorder_guard.py`,
`tests/test_anti_goals_reorder.py`.

**Interfaces produced:**
- `cover.days_of_cover(stock: int, daily_rate: Decimal) -> Decimal | None` (None when rate ≤ 0).
- `trend.trend_of(units: Sequence[int], usable: Sequence[bool]) -> str` → `'rising'|'falling'|'flat'|'unknown'`:
  recent = usable-day rate of the last 28 days, previous = the 28 before; `unknown` if previous total < 10
  units or no usable day in either; falling if recent ≤ 0.7 × previous; rising if ≥ 1.3 ×.
- `plan.ReorderInput(stock, daily_rate: Decimal, lead_time_days, cover_target_days, season: str|None, today: date, trend: str)`
  and `plan.reorder_plan(i) -> ReorderPlan | None` with fields `order_quantity: int, days_of_cover: Decimal,
  capped: bool, cap_reason: 'season_ending'|'out_of_season'|'falling'|None, season_end: date|None, daily_rate_used: Decimal`.
  Rules: reorder point = lead time + 7 days (REVIEW_DAYS, Claude's call); no plan if cover ≥ reorder point or rate unknown.
  Uncapped order = ceil(rate × (L + C) − stock). Season ending (season_end within L + C days): only demand from
  arrival (today + L) to season end (inclusive) minus stock left at arrival (max(0, stock − rate × L));
  season already over / out of season → 0. Falling trend → rate used = rate × 0.7 … no: rate used = min(rate, rate of last 7 usable days)
  passed as `recent_rate` in the input. Order ≤ 0 → None.

**Tests (first, hand numbers):**
- cover: stock 14, rate 3.5 → 4; rate 0 → None.
- plan, no season: stock 14, rate 3.5, L 7, C 14 → cover 4 < 14 → order = ceil(3.5 × 21 − 14) = ceil(59.5) = **60**.
- plan, cover high: stock 100, rate 3.5 → cover 28.57 ≥ 14 → None.
- **Umbrellas, end of winter** (anti-goal): today 2027-03-25, season winter (ends 03-31), stock 0, rate 5.72
  (120 / 21), L 7, C 14 → arrival 2027-04-01 after the season → **no order** (None); unguarded would be 121.
- **Umbrellas, 12 days left:** today 2027-03-20, stock 10, rate 4, L 7, C 14 → arrival 03-27; days 03-27..03-31 = 5;
  stock at arrival max(0, 10 − 28) = 0 → order = ceil(4 × 5) = **20** (capped, `season_ending`); unguarded 74.
- **Summer shirts, end of summer** (anti-goal): today 2027-09-20, season summer (ends 09-30), stock 0, rate 9.52
  (200 / 21), L 7, C 14 → arrival 09-27; 4 days → ceil(9.52 × 4) = ceil(38.08) = **39** < 200, capped.
- falling: rate 4, recent_rate 2, trend falling, stock 10, L 7, C 14 → rate used 2 → cover 10/2… wait cover uses rate used:
  cover = 5 < 14 → order = ceil(2 × 21 − 10) = **32**, capped `falling`.
- `all_year` season with the same numbers as the first plan → 60, not capped.
- trend: previous 28 days 2/day, recent 28 days 1/day → falling; recent 3/day → rising; previous total 9 → unknown.

### Task 3.3 (M-3.1 + M-3.2 + M-3.3): dead stock, discount, bundle — pure, tests first

**Files:** create `backend/app/deadstock/{__init__,detect,discount,bundle}.py`; tests
`tests/test_dead_stock_detect.py`, `tests/test_discount.py`, `tests/test_bundle.py`.

**Interfaces produced:**
- `detect.DeadStockInput(product_id, stock: int, last_sale_day: date|None, first_seen_day: date, today: date, dead_days: int)`;
  `detect.is_dead(i) -> bool` (stock > 0, and no sale in the last `dead_days` days, and first seen ≥ `dead_days` ago);
  `days_without_sale(i) -> int`.
- `discount.price_floor(cost: Decimal, vat_rate: Decimal, min_margin: Decimal) -> Decimal` =
  ceil to whole shekel of cost / (1 − m) × (1 + v). `discount.suggest_discount(price, cost, vat_rate, min_margin, max_discount)
  -> DiscountSuggestion | None` (new_price = max(floor, round-down-to-shekel(price × (1 − max_discount))); None if new_price ≥ price).
- `bundle.bundle_floor(costs, vat_rate, min_margin)`, `bundle.suggest_bundle(dead: BundleItem, partner: BundleItem, vat_rate,
  min_margin, bundle_discount=Decimal("0.15")) -> BundleSuggestion | None` (offer = max(floor, round-down((Pa+Pb) × 0.85));
  None if offer ≥ Pa + Pb). `bundle.pick_partner(dead_product_id, candidates) -> candidate | None`
  (has cost, stock ≥ 5, sold ≥ 5 units in 30 days, not dead, prefer same product_type, then most units).

**Tests (first, hand numbers):**
- detect: last sale 61 days before today, dead_days 60, stock 3 → dead; last sale 59 days → not; stock 0 → not;
  never sold and first seen 70 days ago → dead; never sold, first seen 10 days ago → not (new product).
- floor: cost 60, VAT 0.18, m 0.15 → 60 / 0.85 = 70.588… × 1.18 = 83.294… → **84**.
- discount: price 117, cost 60, max 0.30 → 117 × 0.7 = 81.9 → 81 < 84 → new price **84** (28.2% off).
  Profit check at 84: 84 / 1.18 = 71.19 − 60 = 11.19; 11.19 / 71.19 = 15.7% ≥ 15%.
- discount: price 117, cost 85 → floor 85/0.85 = 100 × 1.18 = 118 ≥ 117 → **None**.
- bundle (intent example): case cost 20 price 49, charger cost 40 price 99, m 0.15 → floor = 60/0.85×1.18 = 83.29 → 84;
  148 × 0.85 = 125.8 → 125 → offer **125**.
- bundle never at a loss: 1000 random (seeded) cost/price pairs (costs 1–500, prices 0.5×–3× cost) → for every non-None offer,
  `offer / (1+v) − (ca + cb) ≥ m × offer / (1+v)`; floor ≥ cost always.

### Task 3.4 (S-3.4 + M-3.4): type 1 and type 3 decisions, in the decisions screen

**Files:** migration `0014_decision_kinds.py`; create `backend/app/reorder/{load,decisions,decisions_job}.py`,
`backend/app/deadstock/{load,decisions,decisions_job}.py`; modify `app/worker.py`, `app/jobs.py`,
`app/decisions/routes.py` (new columns + `variant_title`, `related_product_title`), `app/llm/fake.py`
(DraftLLM sentences for every new reason; dispatch by `facts["reason"]`); frontend `api/decisions.ts`,
`DecisionCard.tsx` (shows variant + bundle partner), locales (`decisions.reason.*`, `decisions.numbers.*`).
Tests: `tests/test_reorder_decisions.py`, `tests/test_reorder_decisions_job.py`, `tests/test_dead_stock_decisions.py`,
`tests/test_dead_stock_decisions_job.py`, migration constraint tests, DecisionsList test for a reorder + bundle card.

**Interfaces consumed:** Tasks 3.1–3.3. Rate = the variant's mean of `mart.forecasts.units` over the next 28 days
(USE_MODEL is False, so this is the 28-day average); recent rate = usable-day mean of the last 7 days of `mart.daily_sales`.
Stock = current `core.stock_levels.available` summed over locations (tracked variants only). Dead stock uses
`mart.daily_sales` for last sale and `core.products.platform_created_at` for first seen. Cost/VAT from the existing
cost history (`app/costs`) and `core.vat_rates` (rate on today). A product without cost: no type 3 decision.
**Confidence (Claude's call):** reorder high if ≥ 56 usable days and trend not unknown, medium if ≥ 28, else low;
capped decisions at most medium. Dead stock high if days_without_sale ≥ 2 × dead_days, else medium.
**Numbers:** reorder: `units_in_stock, daily_forecast, days_of_cover, supplier_lead_time, cover_target, order_quantity`
(+ `days_to_season_end` when season-capped). Discount: `days_without_sale, units_in_stock, current_price, cost, lowest_sensible_price,
suggested_price, discount_percent, min_margin`. Bundle: `days_without_sale, units_in_stock, bundle_cost, lowest_sensible_price,
bundle_price, separate_price, min_margin`.
**Jobs:** `reorder_decisions_store`, `dead_stock_decisions_store` (fixed job ids, nightly crons after the forecast at 02:50 / 02:55,
and queued after the first history sync), same refresh / stale / 30-day rules as `app/profit/decisions_job.py`.

### Task 3.5 (S-3.5): email alerts, one per event

**Files:** migration `0015_alerts.py`; create `backend/app/email/{__init__,base,outbox}.py`, `backend/app/alerts/{__init__,urgent,job}.py`;
modify worker/jobs (run after reorder decisions), `app/config.py` (`EMAIL_PROVIDER=outbox` only); a read-only
`GET /stores/{id}/alerts` list; `make mailbox` prints the last 20 outbox emails (subject + to, never secrets).
**Rule:** urgent = a pending reorder decision with days_of_cover < supplier_lead_time (runs out before delivery).
Event key = `(store, 'run_out', variant, decision_id)`; `core.alert_events` UNIQUE on it → one email per event even if the job runs hourly.
Email to every member's account email, text in Hebrew, numbers only from the decision (number check on the LLM-free template too).
`OutboxEmail` (FAKE) writes the email to `core.email_outbox` and the log (address masked in the log). No real sending.
**Tests:** two runs → one email; a second urgent variant → second email; store B's member never gets store A's email; alerts off → none.

### Task 3.6 (M-3.5 + M-3.6): executor with snapshot, log and undo; bundles; ask-the-owner

**Files:** migration `0016_actions.py`; create `backend/app/actions/{__init__,plan,executor,routes}.py`,
`backend/app/platforms/demo.py`; modify `app/platforms/base.py` (`StoreWriter`), `app/platforms/shopify.py`
(writes), `app/platforms/__init__.py` (+ demo), `app/decisions/routes.py` (approve → action), `app/config.py`
(`EXECUTOR_STORES`); frontend `api/actions.ts`, `DecisionCard.tsx` (action status, Undo, "I did it"),
`ActionsScreen.tsx` (log) + tests, locales.
**Rules (tests first):**
- `plan.action_for(decision) -> PlannedAction | None` (pure): discount → `discount` (price = suggested, compare_at = current);
  bundle → `bundle`; reorder → `ask_owner`; profit → `ask_owner`; promote → `ask_owner`.
- Executor (`executor.execute(store_id, action_id, engine, writer, now)`): refuse unless allowed (`executor_disabled`);
  read the variants' prices now → save `before` → write → read back → save `after` → `done` → log each step.
  Failure in the middle → restore what was already changed, status `failed`, log.
- Undo: read the store now; if any variant's price/compare_at ≠ `after` → 409 `changed_since`, nothing written;
  else write `before` back exactly; bundle → delete the created product; status `undone`; log.
- Approve of an executable decision executes it in the same request (owner clicked approve = the approval); approve
  without permission to execute still records approval and leaves the action `failed` with `executor_disabled`.
**Tests (hand numbers):** a discount on a variant at 117.00 (compare_at null) → after: price 84.00, compare_at 117.00;
undo → 117.00 / null exactly. Two variants of a product at 117.00 and 99.00 → no discount action (prices differ).
A change without approval is impossible: no endpoint executes a pending decision (test every action route with a pending decision → 409).
Shopify writer: GraphQL `productVariantsBulkUpdate` body checked against MockTransport; `userErrors` → failure.

### Task 3.7 (S-3.6): types 1–3 together on a demo store + fixes

**Files:** create `backend/scripts/seed_demo_store.py`, Makefile target `seed-demo`; `tests/test_types_1_to_3_together.py`
(one store, all jobs in order: daily sales → forecast → profit / reorder / dead stock decisions → approve a discount →
undo); fix what it finds.
**Demo data:** platform `demo`, store "חנות הדגמה (נתונים מזויפים)", 24 products incl. מטריה, חולצת קיץ, מטען, כיסוי לטלפון,
תיק בית ספר, 2 dead products, 1 product sold at a loss, 2 products without cost; 400 days of orders generated with a fixed
seed and a seasonal shape; costs; stock; season tags confirmed for the seasonal ones. Prints the URL with `?store=<id>`.
