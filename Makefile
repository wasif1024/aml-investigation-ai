.DEFAULT_GOAL := help
.PHONY: help up down check format

help: ## Show the commands
	@grep -E '^[a-z-]+:.*## ' Makefile | sed -E 's/:.*## /|/' | awk -F'|' '{printf "  %-8s %s\n", $$1, $$2}'

up: ## Start PostgreSQL and Keycloak
	docker compose up -d

down: ## Stop them and keep the data
	docker compose down

check: ## Formatting, linting and tests, as CI runs them
	uv run ruff format --check .
	uv run ruff check .
	uv run pytest -q

format: ## Apply formatting
	uv run ruff format .
