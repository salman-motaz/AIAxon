# Shortcuts for daily work. Everything runs inside Docker. Run `make` to list commands.

-include .env
API_PORT ?= 8000

.PHONY: help up down logs test fmt lint

help: ## List the commands
	@grep -hE '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-6s %s\n", $$1, $$2}'

up: ## Start database, Redis and API (rebuilds the API image if needed)
	docker compose up -d --build --wait
	@echo "API is up: http://localhost:$(API_PORT)/health"

down: ## Stop everything (database data is kept)
	docker compose down

logs: ## Follow the API logs
	docker compose logs -f api

test: ## Run the backend tests (starts database and Redis if needed)
	docker compose run --rm api pytest $(ARGS)

fmt: ## Format the code and fix simple lint issues
	docker compose run --rm --no-deps api sh -c "ruff format . && ruff check --fix ."

lint: ## Check formatting and lint without changing files
	docker compose run --rm --no-deps api sh -c "ruff check . && ruff format --check ."
