# AIAxon

An AI agent for online store owners: it connects to the store through its API, calculates the real situation (stock, profit, dead stock, seasons) and gives the owner clear decisions to approve, with a plain explanation, a log and an undo.

Graduation project — Software Engineering, Azrieli College of Engineering, Jerusalem.
Team: Moataz Sharbati, Salman Nairoukh · Supervisor: Dr. Nissim Harel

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
| `make tunnel` | Public HTTPS address to the API, for Shopify (see below) |

### Port already in use?
If `make up` fails with "port is already allocated", copy `.env.example` to `.env` (it is git-ignored) and pick free ports:
```bash
API_PORT=8001
DB_PORT=5433
REDIS_PORT=6380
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
6. Open `<PUBLIC_BASE_URL>/stores/connect/shopify?store=aiaxon-dev` in **Chrome** (Safari can show ngrok's warning page blank), press **Visit Site**, then approve. You should see `{"connected": true, ...}`.

`read_all_orders` is not requested yet: Shopify takes the request only after the app's distribution method is chosen (Week 7). Until then the app reads the last 60 days of orders.

Login does not exist yet (M-1.1): in development every request acts as one fake account (`app/auth.py`); with `APP_ENV=production` it refuses. Shopify access tokens expire after 1 hour; `access_token_for()` renews them with the refresh token (90 days).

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
  migrations/       Alembic database migrations
  tests/            pytest tests (run against the real database and Redis)
docker-compose.yml  PostgreSQL 17 + Redis 7 + API for local development
Makefile            the commands above
```

## Branches
`main` — stable, updated at phase gates · `dev` — integration · `feature/<step-id>-<name>` — one per plan step
