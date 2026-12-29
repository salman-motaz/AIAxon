# Hosting guide (Week 12, first version online)

**Not deployed — prototype.** Nothing here has been run on a hosting provider: no account was
created and no secret was set. Deploying needs the team's decision (it acts in the outside world).

## What runs where

| Part | Image / service | Notes |
|---|---|---|
| web | `frontend/Dockerfile.prod` (nginx) | Serves the built React app; forwards `/api/...` to the api without the `/api` prefix |
| api | `backend/Dockerfile.prod` | Runs `alembic upgrade head`, then uvicorn on `$PORT` (default 8000). Health: `/health` |
| worker | same image as api | Command `arq app.worker.WorkerSettings`. No port. Must run all the time (hourly and nightly jobs) |
| PostgreSQL | managed service | Version 17, as in development |
| Redis | managed service | Job queue and login attempt counter |

## Environment variables (names only)

api and worker (from `backend/app/config.py`):

- Required: `DATABASE_URL`, `REDIS_URL`, `APP_ENV` (`production`).
- Needed for a working site: `APP_BASE_URL`, `PUBLIC_BASE_URL`, `TOKEN_ENCRYPTION_KEY`,
  `SHOPIFY_CLIENT_ID`, `SHOPIFY_CLIENT_SECRET`.
- Optional: `SHOPIFY_SCOPES`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `LLM_PROVIDER`.
- `DEV_ACCOUNT_EMAIL` is for development only.

Migrations (api): `ADMIN_DATABASE_URL` (owner role), `APP_DB_PASSWORD`. `PORT` is optional.

web: `API_UPSTREAM` (backend address, no trailing slash), `PORT` (default 80).

Database URLs must start with `postgresql://` (change `postgres://` if the host gives that).
Secrets go into the host's secret settings, never into the repo or an image. Losing or changing
`TOKEN_ENCRYPTION_KEY` makes saved store tokens unreadable (stores must reconnect).

## Database roles (important)

- **Owner** (`ADMIN_DATABASE_URL`): runs the migrations.
- **`aiaxon_app`** (`DATABASE_URL`): what the app queries with; Row-Level Security applies to it.
  Migration 0001 creates it with `APP_DB_PASSWORD`, so the owner needs the `CREATEROLE` right.
  If the role already exists, the migration leaves its password as it is. `DATABASE_URL` must
  use `aiaxon_app` with that same password, **never the owner**.
- The owner also needs to **bypass Row-Level Security** (superuser or `BYPASSRLS`). Migration 0004
  has two `SECURITY DEFINER` functions (`core.connected_store_ids`, `core.store_id_for`) that run
  with the owner's rights, and the tables use `FORCE ROW LEVEL SECURITY`. Locally the owner is a
  superuser. Without this right on a host, the functions find no stores: scheduled jobs and
  webhooks silently do nothing. **Check that the provider allows it before choosing.** If it does
  not, a new migration is needed first.

## Steps on a free-tier host

1. Choose providers. Check the current free limits before choosing (the plan's Week 10 check),
   including: does the worker stay awake, do services sleep when idle, how long is data kept,
   is a card required (our budget is zero).
2. Prefer an **EU region**, and put web, api, worker, PostgreSQL and Redis in the same one.
3. Create PostgreSQL and Redis. Keep them private if the host allows it.
4. Create the api service from `backend/Dockerfile.prod` (build context `backend`), set its
   variables and the health check `/health`. **Migrations run every time the api starts**, so
   run one api instance, and check its log on the first start.
5. Create the worker from the same image with the worker command and the same variables. Start
   it after the api has finished migrating.
6. Create the web service from `frontend/Dockerfile.prod` (build context `frontend`) and set
   `API_UPSTREAM`. It must be served over **HTTPS**.
7. Set `APP_BASE_URL` to the web address and `PUBLIC_BASE_URL` to the API's public HTTPS address
   (or the web address followed by `/api`, if the api has no public address of its own).
8. Check `<web address>/api/health`, then sign up and log in.

## Addresses to update

Shopify Dev Dashboard, app `AIAxon` (then release the new version):

- App URL: `PUBLIC_BASE_URL`
- Allowed redirection URL: `<PUBLIC_BASE_URL>/stores/callback/shopify`
- Webhooks arrive at `<PUBLIC_BASE_URL>/webhooks/shopify`. The app registers them during a
  store sync, so check after changing the address that they point to the new one.

Google sign-in (if on): redirect URI `<APP_BASE_URL>/api/auth/google/callback`.

## Local production-like run

1. In `.env`, set `POSTGRES_PASSWORD` and `APP_DB_PASSWORD` (letters and digits only). The other
   variables are read from `.env` too.
2. `make prod-up`, open `http://localhost:8080` (or `WEB_PROD_PORT`). `make prod-down` stops it.

It uses its own containers and database, separate from development. Both passwords are fixed
when the database is first created.

**Login:** with `APP_ENV=production` the session cookie is HTTPS-only. Some browsers may not keep
it over plain http, so either put an HTTPS proxy or tunnel in front, or use this run only to check
that the images build and start.

## Not covered

Backups, monitoring, a custom domain, automatic deploys from CI, and more than one api instance.
If the api gets a new internal address, restart web (nginx looks the name up at start).
