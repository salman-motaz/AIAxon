# Prototype architecture — shared decisions for every phase

> Prototype branch `prototype/full-plan-v1`. Built from `docs/plan.md` (every step not ticked yet)
> and `docs/intent.md`. Every implementer reads this file first. Where it says **Claude's call**,
> the choice is not in the intent or plan and is listed in `docs/prototype/REPORT.md` §6.

## Rules that bind every task (verbatim from intent §5, §10, §14)

- The LLM never calculates and never invents a number. Every number comes from code. Every LLM text
  goes through `app.llm.explain.explain()` (number check) — no exceptions.
- Nothing changes in a store without the owner's approval. Every action has a snapshot, a log and an undo.
- Every table with store data has `store_id`, `ENABLE` + `FORCE ROW LEVEL SECURITY`, the
  `store_isolation` policy (copy migration 0012), and an isolation test (store A can't read B).
- Calculation code is pure (no database, network or clock): pass `now`/`today` in.
- Money is never a float (`Decimal` / `NUMERIC(18,4)`). Times stored in UTC (`timestamptz`). VAT from
  `core.vat_rates` (dated), via `app.money.vat`.
- Platform code (Shopify, LLM, email, ads, OCR) stays behind its own interface/adapter.
- Database changes only through migrations (Alembic, raw SQL like the existing ones, next free number,
  `down_revision` = the previous one — one straight line).
- Access keys encrypted, never logged. No customer personal data.
- No purchase cost → no profit, discount, bundle or promotion decision for that product.
- UI text only through i18n (he default, ar, en; RTL). Logical Tailwind classes (`ms-`, `text-start`).
- Tests first for money, store changes and anti-goals, with numbers calculated by hand in a comment.
- Subagents never run `git commit`, `git push`, `git stash`, `git checkout` or `git reset`.
- Style: plain code, docstrings that explain *why*, like the existing modules.

## Checks (run all five before reporting done)

`make lint` · `make test` · `make web-lint` · `make web-test` · `make web-build` (`make fmt` fixes format).
Only one agent runs at a time (they share the `aiaxon_test` database and the Docker project).

## Migration order (one straight line)

| # | Step | Content |
|---|---|---|
| 0013 | S-3.1 / S-3.2 | `core.store_settings` (one row per store), `core.product_seasons`, `core.product_lead_times` |
| 0014 | S-3.4 / M-3.4 | `core.decisions`: `variant_id`, `related_product_id`; reasons per type; one-pending index updated |
| 0015 | S-3.5 | `core.alert_events`, `core.email_outbox` |
| 0016 | M-3.5 / M-3.6 | `core.actions`, `core.action_log`; `core.stores.platform` allows `'demo'` |
| 0017 | M-4.x | `core.ad_periods` |
| 0018 | Phase-3 review fix | `core.product_seasons.suggest_attempted_at` (retry a failed suggestion at most weekly) |
| 0019 | S-4.2 | `core.invoices`, `core.invoice_lines`; `core.variant_costs.source` allows `'invoice'` |
| 0020 | S-4.3 | `core.usage_events` |
| 0021 | S-5.2 | `mart.store_seasons` |
| 0022 | S-6.2 | `core.ad_campaign_stats` (Meta read-only, fake data) |

0017 (Task 4.1) also widened the decision number-name rule to `^[a-z_][a-z0-9_]*$` (for `units_sold_30d`).

If a task needs a table not listed, it takes the next free number and says so in its report.

## Settings (`core.store_settings`, 0013) — Claude's call for every default

| Column | Type | Default | Used by |
|---|---|---|---|
| `store_id` | uuid PK → stores | | |
| `default_lead_time_days` | integer > 0 | 7 | type 1 (supplier lead time) |
| `cover_target_days` | integer > 0 | 14 | type 1 (stock to have after the delivery arrives) |
| `min_margin_percent` | numeric(5,2) 0–90 | 15 | types 3 and 4 (owner's minimum margin) |
| `dead_stock_days` | integer > 0 | 60 | type 3 (no sale for this long + in stock) |
| `max_discount_percent` | numeric(5,2) 1–90 | 30 | type 3 discount |
| `alerts_enabled` | boolean | true | S-3.5 |
| `updated_at`, `updated_by` | | | |

A store with no row uses the defaults (read with `COALESCE` / a pure `Settings` dataclass with the
defaults in one place: `app/settings/store_settings.py`). API: `GET/PUT /stores/{id}/settings`.

## Seasons (S-3.1)

- Season codes: `winter`, `summer`, `ramadan`, `holidays`, `back_to_school`, `all_year`.
- `core.product_seasons(store_id, product_id PK-with-store, season, source 'llm'|'owner',
  status 'suggested'|'confirmed', suggested_season, updated_at, updated_by)`.
- `app/seasons/calendar.py` (pure): the general season windows in Israel (**Claude's call**, editable
  in one table): winter 1 Nov – 31 Mar; summer 1 May – 30 Sep; back_to_school 1 Aug – 15 Sep;
  holidays = Rosh Hashana–Sukkot (Sep–Oct) and Passover (Mar–Apr) windows from a dated table per year;
  ramadan from a dated table per year (2026–2030). `season_end_after(season, today) -> date | None`
  (the end of the window `today` is inside, else None), `in_season(season, day) -> bool`.
  `all_year` never ends.
- The LLM suggests a season from the product's title + type only through
  `app/seasons/suggest.py`: the answer must be exactly one season code, anything else → no suggestion.
  The owner confirms or corrects on the Seasons screen. The guard uses the confirmed season, else the
  suggested one (conservative: it can only make an order smaller).

## LLM (S-3.1)

- `app/llm/openai_compatible.py`: an adapter for any OpenAI-compatible chat endpoint (Groq, Gemini's
  OpenAI endpoint, OpenRouter free models) via `httpx2`. Used only when `LLM_PROVIDER=openai_compatible`
  **and** `LLM_API_KEY` is set; otherwise `get_llm()` falls back to `DraftLLM` (FAKE). The key is a
  `SecretStr`, never logged. Tests use `httpx2.MockTransport` only — no network in tests.
- `DraftLLM` (FAKE) grows one sentence builder per decision reason, and a keyword season classifier.

## Decisions (0014)

Types stay `reorder | profit | dead_stock | promote`. New columns: `variant_id` (nullable, for type 1),
`related_product_id` (nullable, the bundle partner). Allowed reasons:

| type | reasons |
|---|---|
| reorder | `reorder` (order N), `reorder_capped` (season ending / falling trend: smaller order) |
| profit | `loss`, `thin_margin`, `stop_selling` (M-6.1), `cost_rise` (S-6.2) |
| dead_stock | `discount`, `bundle` |
| promote | `promote` |

One pending decision per subject (changed in Task 3.4's review): profit per (store, product, reason); reorder per
(store, product, variant); dead_stock per (store, product) — `NULLS NOT DISTINCT` indexes, and a reason flip updates the
pending row in place. Every decisions job follows `app/profit/decisions_job.py`: read → explain
outside a transaction → write in one transaction; refresh pending, delete stale pending, skip what the
owner decided in the last 30 days. Number names: lowercase + `_`, units `ILS|units|days|percent`, values
decimal strings; every new name gets an i18n label in `decisions.numbers.*` in he/ar/en.

## Actions (M-3.5, M-3.6, 0016)

- `core.actions(id, store_id, decision_id, kind 'price_change'|'discount'|'bundle'|'ask_owner',
  status 'waiting_owner'|'done'|'failed'|'undone'|'owner_done', before jsonb, after jsonb,
  platform_ref text, error text, created_at, done_at, undone_at, created_by)`; `core.action_log`
  (append-only: action_id, store_id, at, event, details jsonb).
- Platform write interface (`app/platforms/base.py`, `StoreWriter` protocol): `read_variant_price`,
  `set_variant_price(price, compare_at_price)`, `create_bundle(title, price, product ids)`,
  `delete_bundle(ref)`. Shopify implementation via GraphQL (tested with MockTransport; needs scope
  `write_products`, **not requested on any real store**). `DemoPlatform` (FAKE) changes only our own
  copy in `core.variants` / a demo bundle row, for the local demo.
- Executor runs only for stores whose platform is `demo`, or whose `platform_store_id` is in the
  setting `EXECUTOR_STORES` (comma list, empty by default). Anything else → `executor_disabled`.
- Approve → (if executable) snapshot → change → log; undo → check the store still has exactly what we
  set (else `changed_since`, nothing touched) → restore the snapshot exactly → log.
- Reorder decisions are "ask the owner": approve creates an `ask_owner` action; the owner marks it done.

## Demo store (S-3.6)

`make seed-demo`: a store on platform `demo` for the dev account, with Hebrew products (umbrellas,
summer shirts, chargers, phone cases, school bags…), 400 days of orders, stock, costs (a few missing on
purpose), then daily sales → forecast → every decisions job. Clearly named "Demo store (fake data)".

## Frontend

Keep React + Tailwind + shadcn/ui and the existing patterns (`src/api/*.ts` with `request()`,
`chooseStore`, one screen component + test per screen, i18n keys in all three locales). Nav tabs added
in this order: stats, decisions, profit, costs, seasons, promote, invoices, actions, evidence, settings, team.
