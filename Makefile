.DEFAULT_GOAL := help
.PHONY: help up down check format evaluate-m1 secrets-check

help: ## Show the commands
	@grep -E '^[a-z-]+:.*## ' Makefile | sed -E 's/:.*## /|/' | awk -F'|' '{printf "  %-8s %s\n", $$1, $$2}'

up: ## Start PostgreSQL and Keycloak
	docker compose up -d

down: ## Stop them and keep the data
	docker compose down

check: ## Formatting, linting and tests, as CI runs them
	uv run ruff format --check .
	uv run ruff check .
	uv run python scripts/check_secrets.py
	uv run pytest -q
	uv run python -m aml_phase1.evaluation --seed 2026

format: ## Apply formatting
	uv run ruff format .

evaluate-m1: ## Run the deterministic Phase 1 M1 evaluation
	uv run python -m aml_phase1.evaluation --seed 2026

secrets-check: ## Check local secret-file hygiene without reading values
	uv run python scripts/check_secrets.py
