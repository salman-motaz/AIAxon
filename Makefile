# Shortcuts for daily work. Everything runs inside Docker. Run `make` to list commands.

-include .env
API_PORT ?= 8000
# Passed to the seed script by name only, so secrets never appear in a command line.
export DEV_STORE DEV_STORE_CLIENT_ID DEV_STORE_CLIENT_SECRET

.PHONY: help up down logs test fmt lint migrate psql tunnel seed-store

help: ## List the commands
	@grep -hE '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-6s %s\n", $$1, $$2}'

up: ## Start database, Redis and API (rebuilds the API image if needed)
	docker compose up -d --build --wait
	@echo "API is up: http://localhost:$(API_PORT)/health"

down: ## Stop everything, tunnel included (database data is kept)
	docker compose --profile tunnel down

logs: ## Follow the API logs
	docker compose logs -f api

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

seed-store: ## Fill the Shopify dev store with test data (see README). ARGS=--dry-run to preview
	docker compose run --rm --no-deps -e DEV_STORE -e DEV_STORE_CLIENT_ID -e DEV_STORE_CLIENT_SECRET api python -m scripts.seed_dev_store $(ARGS)

tunnel: ## Open the public HTTPS address to the API (needs NGROK_* in .env)
	@test -n "$(NGROK_AUTHTOKEN)" -a -n "$(NGROK_DOMAIN)" || { echo "Set NGROK_AUTHTOKEN and NGROK_DOMAIN in .env first (see README)."; exit 1; }
	docker compose --profile tunnel up -d tunnel
	@echo "Tunnel: https://$(NGROK_DOMAIN)/health  (stop with: make down)"
