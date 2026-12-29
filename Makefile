# Shortcuts for daily work. Everything runs inside Docker. Run `make` to list commands.

-include .env
API_PORT ?= 8000
WEB_PORT ?= 5173
# Passed to the seed script by name only, so secrets never appear in a command line.
export DEV_STORE DEV_STORE_CLIENT_ID DEV_STORE_CLIENT_SECRET

.PHONY: help up down logs logs-worker test fmt lint migrate psql tunnel seed-store seed-decisions seed-demo key sales-report usage-report dataset backtest backtest-model seasons-dataset backtest-decisions scenarios web web-test web-lint web-build prod-up prod-down mailbox

help: ## List the commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-15s %s\n", $$1, $$2}'

up: ## Start database, Redis and API (rebuilds the API image if needed)
	docker compose up -d --build --wait
	@echo "API is up: http://localhost:$(API_PORT)/health"

down: ## Stop everything, tunnel and frontend included (database data is kept)
	docker compose --profile tunnel --profile web down

logs: ## Follow the API logs
	docker compose logs -f api

logs-worker: ## Follow the background worker logs (store syncs)
	docker compose logs -f worker

test: ## Run the backend tests (starts database and Redis if needed)
	docker compose run --rm api pytest $(ARGS)

migrate: ## Apply new database migrations (make up also does it)
	docker compose run --rm --no-deps api alembic upgrade head

psql: ## Open a SQL prompt on the dev database (as the owner)
	docker compose exec db psql -U aiaxon aiaxon

fmt: ## Format the code and fix simple lint issues
	docker compose run --rm --no-deps api sh -c "ruff format . && ruff check --fix ."

lint: ## Check formatting and lint without changing files
	docker compose run --rm --no-deps api sh -c "ruff check . && ruff format --check ."

MAILBOX_DB ?= aiaxon
mailbox: ## Show the last 20 alert emails (FAKE outbox, nothing is really sent)
	docker compose exec db psql -U aiaxon $(MAILBOX_DB) -c "SELECT created_at, regexp_replace(to_address, '^(.)[^@]*', '\1***') AS to_address, subject FROM core.email_outbox ORDER BY created_at DESC LIMIT 20"

seed-store: ## Fill the Shopify dev store with test data (see README). ARGS=--dry-run to preview
	docker compose run --rm --no-deps -e DEV_STORE -e DEV_STORE_CLIENT_ID -e DEV_STORE_CLIENT_SECRET api python -m scripts.seed_dev_store $(ARGS)

seed-decisions: ## Add a demo store with fake decisions for the dev account (development only)
	docker compose run --rm -e WEB_PORT=$(WEB_PORT) api python -m scripts.seed_decisions

seed-demo: ## Demo store with FAKE data + types 1-3 run on it (development only). ARGS="--as-of 2027-03-25"
	docker compose run --rm -e WEB_PORT=$(WEB_PORT) api python -m scripts.seed_demo_store $(ARGS)

key: ## Create TOKEN_ENCRYPTION_KEY in .env if it is missing (never printed)
	@touch .env
	@if grep -q '^TOKEN_ENCRYPTION_KEY=.' .env; then echo "TOKEN_ENCRYPTION_KEY already set."; else \
		KEY=$$(docker compose run --rm --no-deps -T api python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())' 2>/dev/null) && \
		grep -v '^TOKEN_ENCRYPTION_KEY=' .env > .env.new; echo "TOKEN_ENCRYPTION_KEY=$$KEY" >> .env.new && mv .env.new .env && \
		echo "TOKEN_ENCRYPTION_KEY written to .env"; fi

tunnel: ## Open the public HTTPS address to the API (needs NGROK_* in .env)
	@test -n "$(NGROK_AUTHTOKEN)" -a -n "$(NGROK_DOMAIN)" || { echo "Set NGROK_AUTHTOKEN and NGROK_DOMAIN in .env first (see README)."; exit 1; }
	docker compose --profile tunnel up -d tunnel
	@echo "Tunnel: https://$(NGROK_DOMAIN)/health  (stop with: make down)"


sales-report: ## Sales totals per month, to compare with Shopify. STORE=aiaxon-dev
	docker compose run --rm --no-deps api python -m scripts.sales_report $(STORE)

usage-report: ## Beta numbers of every store: decisions accepted / rejected, weekly (counts only)
	docker compose run --rm --no-deps api python -m scripts.usage_report

dataset: ## Download the public Online Retail II dataset into ml/data/ (once, 45 MB)
	@mkdir -p ml/data/online_retail_ii
	@test -f ml/data/online_retail_ii/online_retail_II.xlsx || { \
		curl -fL -o ml/data/online_retail_ii/online_retail_ii.zip https://archive.ics.uci.edu/static/public/502/online+retail+ii.zip && \
		unzip -o ml/data/online_retail_ii/online_retail_ii.zip -d ml/data/online_retail_ii; }
	@echo "Dataset ready: ml/data/online_retail_ii/"

backtest: ## Score the simple forecasting methods on the dataset -> ml/results/
	docker compose run --rm --no-deps -v $(CURDIR)/ml:/ml api python -m scripts.backtest_simple

backtest-model: ## Score the forecast model against the simple methods -> ml/results/
	docker compose run --rm --no-deps -v $(CURDIR)/ml:/ml api python -m scripts.backtest_model $(ARGS)

seasons-dataset: ## Each store's own seasons (type 5) on the public dataset -> ml/results/store_seasons.md
	docker compose run --rm --no-deps -v $(CURDIR)/ml:/ml api python -m scripts.learn_seasons_dataset

backtest-decisions: ## Backtest the reorder decisions on the dataset (simulation) -> ml/results/
	docker compose run --rm --no-deps -v $(CURDIR)/ml:/ml api python -m scripts.backtest_decisions

scenarios: ## Run every anti-goal / known-answer case -> docs/prototype/evidence/scenarios.md
	docker compose run --rm --no-deps -v $(CURDIR)/docs:/docs api python -m scripts.scenario_report

web: ## Start the frontend dev server (Vite, hot reload)
	docker compose --profile web up -d web
	@echo "Frontend: http://localhost:$(WEB_PORT)  (first start installs packages, give it a minute; logs: docker compose logs -f web)"

web-test: ## Run the frontend tests
	docker compose run --rm --no-deps web sh -c "npm ci && npm test"

web-lint: ## Check the frontend with ESLint and the TypeScript compiler
	docker compose run --rm --no-deps web sh -c "npm ci && npm run lint && npx tsc -b"

web-build: ## Build the frontend for production (checks it compiles)
	docker compose run --rm --no-deps web sh -c "npm ci && npm run build"

prod-up: ## Build and start the production images locally (see docs/prototype/HOSTING.md)
	docker compose -f docker-compose.prod.yml up -d --build --wait
	@echo "Production-like run: http://localhost:$${WEB_PROD_PORT:-8080} (login needs HTTPS, see HOSTING.md)"

prod-down: ## Stop the production-like run (its database data is kept)
	docker compose -f docker-compose.prod.yml down
