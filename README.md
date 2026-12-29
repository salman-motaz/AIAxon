# AIAxon

An AI agent for online store owners: it connects to the store through its API, calculates the real situation (stock, profit, dead stock, seasons) and gives the owner clear decisions to approve, with a plain explanation, a log and an undo.

Graduation project — Software Engineering, Azrieli College of Engineering, Jerusalem.
Team: Motaz Sharbati, Salman Nairoukh · Supervisor: Dr. Nissim Harel

## Documents
- [`docs/intent.md`](docs/intent.md) — what we build and why (source of truth)
- [`docs/plan.md`](docs/plan.md) — who does what, week by week
- [`AGENTS.md`](AGENTS.md) — rules for AI agents working in this repo

## Stack
Python + FastAPI · PostgreSQL · Redis · React + TypeScript + Vite · Docker

## Getting started

### 1. Install once
- **Docker Desktop** (or Docker Engine with Compose v2), and make sure it is running.
- **make** — already on macOS and Linux. On Windows, work inside WSL2.

You don't need Python or PostgreSQL on your laptop: everything runs inside Docker.

### 2. Run
```bash
git clone https://github.com/salman-motaz/AIAxon.git
cd AIAxon
make up
```
The first `make up` downloads images and installs packages (a few minutes). When it prints `API is up`, open <http://localhost:8000/health>. You should see:
```json
{"status":"ok","database":"ok","redis":"ok"}
```

### 3. Daily commands
| Command | What it does |
|---|---|
| `make up` | Start PostgreSQL, Redis and the API, and apply database migrations. Code changes in `backend/` reload the API by themselves |
| `make down` | Stop everything (database data is kept) |
| `make logs` | Follow the API logs |
| `make test` | Run the backend tests. One file: `make test ARGS=tests/test_health.py` |
| `make migrate` | Apply new database migrations without restarting |
| `make psql` | SQL prompt on the dev database, as the owner (sees every store) |
| `make fmt` | Format the code and fix simple lint issues |
| `make lint` | Check format and lint without changing anything (what CI runs) |
| `make seed-store` | Fill the Shopify dev store with test data (see below) |
| `make seed-decisions` | Development only: a demo store for the dev account (sign up on the website with `dev@aiaxon.local` first) with 3 fake pending decisions (re-running replaces the pending ones). Prints the store id and the website address to open, `http://localhost:<WEB_PORT>/?store=<id>` (`?store=` picks the store when the account has more than one) |
| `make seed-demo` | Development only: the demo store with FAKE data and types 1–3 run on it (see "Demo store (fake data)" below). `ARGS="--as-of 2027-03-25"` for the end-of-winter case |
| `make usage-report` | Beta numbers of every store: decisions accepted / rejected per type and per week (counts only, never an email) |
| `make tunnel` | Public HTTPS address to the API, for Shopify (see below) |
| `make backtest-model` | Score the demand model on the same windows as the simple methods (about 7 minutes; `ARGS="--windows 1"` for a quick check) |
| `make dataset` / `make backtest` | Download the public dataset / score the forecasting methods on it (see below) |
| `make web` | Start the frontend dev server (hot reload), then open `http://localhost:<WEB_PORT>` (default 5173) |
| `make web-test` | Run the frontend tests |
| `make web-lint` | Check the frontend with ESLint and the TypeScript compiler |
| `make web-build` | Build the frontend for production (checks it compiles) |

#### Frontend
- The website is in `frontend/` (React + TypeScript + Vite). Run it with `make web` and open `http://localhost:<WEB_PORT>` (default 5173).
- The website opens on a login screen. The decisions screen loads data from the API, so run `make up` before `make web`. For demo data: sign up on the website with `dev@aiaxon.local`, then run `make seed-decisions`. Vite forwards `/api/...` to the `api` container (`frontend/vite.config.ts`). For now the screen shows the first store of the account; a store picker comes later.
- Translations are in `frontend/src/i18n/locales/` (`he.json`, `ar.json`, `en.json`). Hebrew is the default.
- Never hard-code UI text in a component. Add the key to **all three** files; a test fails if they differ.
- Use `ms-`/`me-`/`ps-`/`pe-`/`text-start` classes, not `ml-`/`mr-`/`pl-`/`pr-`/`text-left`, so the layout mirrors in right-to-left languages (Hebrew, Arabic).

#### CI
- GitHub Actions (`.github/workflows/ci.yml`) runs on every push, and on every pull request to `dev` or `main`.
- It runs the same commands as above, nothing else: `make lint` and `make test` (backend), `make web-lint`, `make web-test` and `make web-build` (frontend).
- Results: the **Actions** tab on GitHub, or the checks at the bottom of the pull request.
- Rule: merge to `dev` only when CI is green.

### Port already in use?
If `make up` fails with "port is already allocated", copy `.env.example` to `.env` (it is git-ignored) and pick free ports:
```bash
API_PORT=8001
DB_PORT=5433
REDIS_PORT=6380
WEB_PORT=5174
```
Then open `http://localhost:<API_PORT>/health`.

### Database
- **Schemas:** `raw` = platform data exactly as received · `core` = cleaned data the system works with · `mart` = computed results (forecasts, profit…).
- **Migrations:** every database change is a file in `backend/migrations/versions/` (Alembic). New file: `docker compose run --rm api alembic revision -m "what it does"`, write the SQL, then `make migrate`.
- **Store isolation (Row-Level Security):** PostgreSQL itself filters every table with store data by the store the current transaction is set to. The API connects as `aiaxon_app`, which cannot switch this off. In code, read or write store data only inside `store_session(store_id)` from `app/db.py`.
- **Every new table with a `store_id` column needs RLS + a policy** (copy the pattern in `0001_database_base.py`). `tests/test_store_isolation.py` fails if one is missing.
- Tests run on a separate database, `aiaxon_test`, rebuilt from the migrations on every `make test`. Your dev data is never touched.

### Tunnel for Shopify (`make tunnel`)
Shopify must reach the API over public HTTPS (app URL, OAuth redirect, webhooks). We use **ngrok**: its free plan gives each account one fixed address, so the Shopify app settings never need changing. Each of us uses his own ngrok account and address.

1. Sign up at <https://ngrok.com> (free, no credit card).
2. Copy `.env.example` to `.env` and fill in `NGROK_AUTHTOKEN` and `NGROK_DOMAIN` from the ngrok dashboard.
3. `make up`, then `make tunnel`. Open the printed `https://…/health` address.

On the free plan, ngrok shows a warning page the first time a **browser** opens the address; click "Visit Site" (remembered for 7 days). Server-to-server calls, like Shopify webhooks, don't see it.

### Connecting a store (`/stores/connect/shopify`)
The owner is sent to Shopify to approve access and comes back to `/stores/callback/shopify`; the store, the owner's membership and the **encrypted** access tokens are saved. Code: `backend/app/platforms/` (store-platform interface + Shopify adapter) and `backend/app/stores/`.

One-time setup:
1. `make key` — creates `TOKEN_ENCRYPTION_KEY` in `.env` (encrypts store tokens; never printed, never commit it).
2. `.env`: `PUBLIC_BASE_URL=https://<your ngrok domain>` (Shopify must reach the API over HTTPS).
3. Shopify **Dev Dashboard** → app **`AIAxon`** (not "Dev Tools"): App URL = your `PUBLIC_BASE_URL`, **Embed app in Shopify admin: off**, Allowed redirection URL = `<PUBLIC_BASE_URL>/stores/callback/shopify`, scopes `read_products,read_inventory,read_locations,read_orders`, protected customer data **Level 1 only**. Release.
4. Copy its Client ID / secret into `.env` as `SHOPIFY_CLIENT_ID` / `SHOPIFY_CLIENT_SECRET`, then `make up` and `make tunnel`.
5. Turn on **two-step authentication** on your Shopify account (accounts.shopify.com → Security). Without it Shopify answers "[TFA] Unauthorized Access" when you approve.
6. `make web`, open `http://localhost:<WEB_PORT>` and log in. In the same browser (**Chrome**; Safari can show ngrok's warning page blank), open `http://localhost:<WEB_PORT>/api/stores/connect/shopify?store=aiaxon-dev` (through the website, so your login cookie is sent) and approve in Shopify. Shopify returns to `<PUBLIC_BASE_URL>/stores/callback/shopify` (press **Visit Site** if ngrok asks), which sends you back to the website with `?connect=<id>`; the website finishes the connection as you and shows "The store is connected".

`read_all_orders` is not requested yet: Shopify takes the request only after the app's distribution method is chosen (Week 7). Until then the app reads the last 60 days of orders.

Why two steps: the callback arrives on the ngrok address, where the website's login cookie is not sent, so it cannot tell whose browser came back. It only checks Shopify's signature and the one-time `state`, then parks the result for 5 minutes and sends the browser to the website. The website finishes it with `POST /stores/connect/finish`, and only the account that started the connection can (otherwise someone could start a connection on their own account, send the Shopify link to a store owner, and get that store). Shopify access tokens expire after 1 hour; `access_token_for()` renews them with the refresh token (90 days).

### Login (email + password, Google)
The owner signs up and logs in on the website. Code: `backend/app/login/` (routes under `/auth`), `backend/app/auth.py` (`current_account_id`: who is asking) and `frontend/src/components/LoginScreen.tsx`.

- **Passwords** are stored only as an **Argon2** hash (`core.accounts.password_hash`). Rules: 8 to 256 characters, nothing else (NIST). Unknown email and wrong password get the same answer, `invalid_credentials`.
- **Too many attempts:** after 10 wrong passwords for one email in 15 minutes, login for that email answers `too_many_attempts` (counter in Redis).
- **Sessions:** after login the browser gets the cookie `aiaxon_session` (HttpOnly, SameSite=Lax, 30 days, HTTPS-only in production). The database keeps only the SHA-256 of the token (`core.sessions`), so a copy of the database gives no working sessions. Logout deletes the session.
- **The browser reaches the API through the website** (`/api/...`, Vite proxy), so the cookie belongs to the website's address, `APP_BASE_URL` (default `http://localhost:<WEB_PORT>`, so it follows `WEB_PORT` by itself).
- **Google (optional):** without `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` the button is hidden and everything else works. To turn it on (free, with your own Google account):
  1. <https://console.cloud.google.com> → create a project → **Google Auth Platform** → configure the consent screen (External, Testing; add yourselves as test users).
  2. **Clients** → create an **OAuth client ID**, type **Web application**, Authorized redirect URI = `<APP_BASE_URL>/api/auth/google/callback` (e.g. `http://localhost:5173/api/auth/google/callback`).
  3. Copy the Client ID / secret into `.env` as `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` (secret: never commit it), then `make up`.
  A Google sign-in with the email of an existing account is linked to it; otherwise a new account is created (no password). Google must say the email is verified.
  Linking **removes the account's password and logs out its other sessions**: sign-up never proves the email, so a password someone else set must not survive. So a person who signed up with a password and later uses Google keeps using Google (until a future "set password" step).
- **Old dev database:** before M-1.1, the fake login created `dev@aiaxon.local` without a password, so signing up with it answers `email_taken`. Remove it once with `make psql`: `DELETE FROM core.accounts WHERE lower(email) = 'dev@aiaxon.local';` (its demo store stays; `make seed-decisions` links it again after you sign up).

### Invite a member
Any member of a store can invite someone; everyone has the same permissions (intent §3). On the website, **Store team** → type the person's email → **Create invite link**, copy the link and send it yourself (WhatsApp, email...). The person opens it, signs in or creates an account **with that email**, is asked **"Join store X?"** and presses **Join**. Code: `backend/app/members/` and `frontend/src/components/MembersPanel.tsx`.

- **Why a link and not an email:** there is no email service yet (intent §15), so the member sends the link.
- **The link is the secret. Treat it like a password and send it only to the invited person.** It is `/?invite=<store id>.<token>`, a long random token, **used once**, valid **7 days**. The database keeps only its SHA-256 (`core.store_invites`), and the token is shown only once, right after creating it. The store id is in the link because Row-Level Security needs it to find the invite.
- **What the email check does and does not do:** the logged-in account's email must be the invited one. This only stops someone **already signed in under a different email** from using a forwarded link. Sign-up does not verify that a person owns their email, so anyone holding the link could sign up with the invited email and join.
- Opening a link never joins silently: the website first asks (`POST /invites/preview`, which changes nothing), and only **Join** calls `POST /invites/accept`. Inviting the same email again replaces the old link; a waiting invite can be cancelled.

### Syncing a store's data (background worker)
Right after a store connects, a **background job** copies its products, variants (price, stock per location) and the **last 12 months of orders** (lines, VAT, discounts, returns). No customer personal data is read. Each object is saved **raw first** (`raw.platform_records`, exactly as Shopify sent it), then in cleaned tables (`core.products`, `core.variants`, `core.variant_prices`, `core.stock_levels`, `core.orders`, `core.order_lines`, `core.refund_lines`). Running it again is safe: nothing is duplicated, and a changed price is kept in `core.variant_prices` with its dates.

- **Worker:** `make up` starts it (service `worker`, `app/worker.py`); `make logs-worker` shows what it does. The API only puts a message in a queue in Redis (ARQ); the worker runs it, so a long sync never blocks a web request.
- **Webhooks (live changes):** the sync subscribes the store to webhooks at `<PUBLIC_BASE_URL>/webhooks/shopify`: orders created / changed, products created / changed / deleted, stock changes, app removed. `POST /webhooks/shopify` checks Shopify's signature, saves the event (`raw.webhook_events`, once even if Shopify retries), and the worker reads the changed object again and saves it. A new order is in our tables within seconds. We ask Shopify for **ids only** in each webhook (`includeFields`), so no customer data reaches us.
- **Hourly catch-up** (worker cron, every hour at :05 UTC): for every connected store, products and stock again plus every order changed since the last sync. A lost webhook (tunnel down, server restarting) is picked up within the hour.
- **Stock history:** Shopify keeps none, so `core.stock_snapshots` keeps each variant's stock per day (the store's own day), updated on every stock change and every catch-up.
- The tunnel must be up (`make tunnel`) for webhooks to reach your laptop. Without it, the catch-up still brings every change, just later.
- **Run again / see results:** `POST /stores/<store_id>/sync`, then `GET /stores/<store_id>/sync` (status, counts, error).
- **Check against Shopify:** `make sales-report STORE=aiaxon-dev` prints gross sales, discounts, returns, net sales, shipping, taxes and total sales per month (store time zone, test orders left out). Compare with Shopify admin → Analytics → Reports → "Total sales over time", same dates, by month.
- **Money** is `NUMERIC` in the database and `Decimal` in Python, never float. **VAT** rates are rows in `core.vat_rates` by start date (17% from 2015-10-01, 18% from 2025-01-01); a new rate is a new migration, never a code change.
- Code: `app/platforms/shopify_data.py` (GraphQL queries, paging, rate limit, webhook subscriptions), `app/sync/save.py` (saving), `app/sync/runs.py` (full sync and catch-up), `app/sync/webhooks.py` (handling an event), `app/sales/totals.py` and `app/money/vat.py` (pure calculations, tested with hand-calculated numbers).
- Not done yet: Shopify's mandatory privacy webhooks (`customers/data_request`, `customers/redact`, `shop/redact`) are needed only for app review; they belong to the Week 7 distribution decision.
- Without `read_all_orders` (Week 7), Shopify shows only orders **created** in the last 60 days. The dev store's orders were all created in Dec 2026 (with older sale dates), so all 12 months come through; a real store's older orders will not, until the request is approved.

### Daily sales (`mart.daily_sales`, for the forecast)
After every sync the worker rebuilds one row **per variant per day** (zero-sales days included, complete days only, in the store's time zone): units sold, orders, net sales and returns without VAT, stock at the end of the day, a **stock status**, and whether the **store was closed**. Code: `app/sales/daily.py` (pure rules, tested) and `app/sales/daily_job.py` (load and save).

- `in_stock` / `out_of_stock`: certain, from the daily stock snapshots (from S-1.4 on).
- `likely_out`: a guess for the past. A stretch with no sales is marked only if the product usually gets at least one order every 2 days (orders, not units: a bulk order of 24 is one event), the chance of that many quiet days at its pace is under 0.1%, sales come back afterwards at half the pace or more, and it lasted at most 6 weeks. The end of a season and dead stock are **not** marked: marking them would teach the forecast that demand continued ("120 umbrellas at the end of winter").
- `store_closed`: the same rule on the whole store's orders. A small store, where days without orders are normal, is never marked.
- Check: monthly `sum(net_sales − returns_value)` equals `make sales-report` for every complete month.

### Forecast backtest on a public dataset (`make backtest`)
The forecast is developed and measured on **Online Retail II** (UCI, CC BY 4.0: two years of one UK online gift shop), never on the dev store and never shown as a real store (intent §9.1). Plan and status: `ml/TRAINING_PLAN.md`.

```bash
make dataset    # once: downloads 45 MB into ml/data/ (not committed)
make backtest   # about 5 minutes; writes ml/results/simple_methods.md
```
The dataset is cleaned into our own sale lines (`backend/scripts/online_retail.py`) and turned into daily sales with the same code as a real store, closed days and likely stock-outs included. Then the last 12 × 28 days are forecast window by window, each only from the days before it, and scored with WAPE. Code: `app/forecast/simple.py` (the methods) and `app/forecast/backtest.py` (WAPE, windows), both pure and tested.

`make backtest-model` runs the demand model (`app/forecast/model.py`) on the same 12 windows and writes `ml/results/model.md`; its simple-method columns must equal `simple_methods.md`.

### Demo store (fake data)
A store that exists only in our database (platform `demo`, FAKE: never synced, no Shopify), for showing types 1–3 together: 26 products (umbrella, summer shirt, charger, phone case, school bag ...), stock, purchase costs (2 products without a cost, on purpose; one raised by the supplier 10 days ago, for the cost-rise card), a delivery cost and made-up payment fees for one product (for the stop-selling card) and 400 days of generated orders with a seasonal shape (fixed seed). Then the worker's jobs run once, in order: daily sales → forecast → seasons (the fake LLM suggests, the script confirms every season as the owner would, except the charger's and the towel's, so the Decisions screen shows the "season not confirmed" banner and a low-confidence charger order) → profit, reorder, dead-stock and promote decisions → urgent alerts (FAKE outbox, nothing is sent). Code: `backend/scripts/seed_demo_store.py`. Finally the script makes three FAKE owner clicks on profit and promote decisions (two approvals, one rejection; no price changes), so the Evidence screen is not empty.

```bash
make up                 # database, Redis, API
make migrate            # apply the migrations (make up also does it)
make web                # then sign up on the website with dev@aiaxon.local (once)
make seed-demo          # the demo store; prints the decisions, the emails and the address to open
```
Open the address it prints, `http://localhost:<WEB_PORT>/?store=<id>`. Expect: reorders for the umbrella (middle of winter) and the charger, both also emailed (`make mailbox`); a loss (earbuds) and a thin margin (USB cable); a discount 117.00 → 84.00 (night light) and a bundle (tablet stand + phone case). Nothing for the summer and school products (out of season), and no profit or dead-stock decision for the 2 products without a cost. Approving the discount changes the demo store's price; undo puts it back (Actions tab).

The end-of-winter case: `make seed-demo ARGS="--as-of 2027-03-25"`. The history then ends on 2027-03-24 and the jobs run as if today were 2027-03-25. Winter ends on 03-31, before a 7-day delivery could arrive, so the umbrellas get **no** order. The statistics and profit screens always use the real date.

Each run deletes the previous demo store (only that one: platform `demo`, `demo-store.local`) and makes it again, so the store id in the address changes. The fake decisions of `make seed-decisions` are a different store and stay.

### Test data in the dev store (`make seed-store`)
Fills the Shopify dev store `aiaxon-dev` with 35 products (Hebrew names, ₪ prices incl. VAT, seasonal items, stock, purchase costs — some missing on purpose) and 250 orders over the last 12 months. Built-in demo cases: a product about to run out, dead stock, a loss, a thin margin, rising and falling sales. Code: `backend/scripts/seed_dev_store/`. The ML does **not** use this data; it trains on the public dataset.

One-time setup (whoever runs it; data is shared, so one run is enough):
1. Shopify **Dev Dashboard** → create an app named `AIAxon Dev Tools`.
2. In its version, select the scopes `write_products`, `write_inventory`, `read_locations`, `write_orders`, and release it.
3. Install the app on `aiaxon-dev`.
   Then app **Settings → Protected customer data access**: select **Level 1: Customer data** only (orders count as customer data) and **Save**. Never select Level 2 (name, email, phone, address): we keep no customer personal data. Immediate on dev stores; public apps need Shopify review.
4. App **Settings** → copy Client ID and Client secret into `.env` as `DEV_STORE_CLIENT_ID` / `DEV_STORE_CLIENT_SECRET` (see `.env.example`). Secret: never commit or share it.

Then:
```bash
make seed-store ARGS=--dry-run          # show what would be created, touch nothing
make seed-store ARGS=--products-only    # products only (1 minute)
make seed-store                         # products + orders: about 1 hour (5 orders / minute limit)
```
Safe to run again: it skips what already exists, so a stopped run continues. It refuses any store that is not a development store, sends no customer data, and does not change stock when creating orders.

### Layout
```
backend/            FastAPI app (Python 3.12, dependencies pinned in uv.lock)
  app/main.py       API entry point and /health
  app/config.py     settings from environment variables
  app/db.py         store_session / account_session: the only way to reach store data
  app/platforms/    store-platform interface + Shopify adapter (OAuth, reading data)
  app/login/        login: passwords, sessions, Google adapter, /auth routes
  app/auth.py       current_account_id: the account of the session cookie
  app/stores/       connecting a store, its tokens, its API routes
  app/members/      store members and invite links
  app/sync/         copying a store's data: full sync, hourly catch-up, webhook events
  app/webhooks/     receiving webhooks (signature check, saved once)
  app/money/        money rules (VAT by date)
  app/sales/        sales figures (pure calculations)
  app/forecast/     demand forecasting: simple methods, WAPE backtest, the model, the nightly job
  app/jobs.py       job queue; app/worker.py runs the jobs
  migrations/       Alembic database migrations
  scripts/          dev tools: seed the dev store, sales report, dataset backtest
  tests/            pytest tests (run against the real database and Redis)
docker-compose.yml  PostgreSQL 17 + Redis 7 + API + worker for local development
ml/                 forecast training plan and results (ml/data/ is downloaded, not committed)
Makefile            the commands above
```

## Branches
`main` — stable, updated at phase gates · `dev` — integration · `feature/<step-id>-<name>` — one per plan step
