.DEFAULT_GOAL := help
.PHONY: help up down check check-dashboard api dashboard format evaluate-m1 rehearse secrets-check

help: ## Show the commands
	@grep -E '^[a-z-]+:.*## ' Makefile | sed -E 's/:.*## /|/' | awk -F'|' '{printf "  %-16s %s\n", $$1, $$2}'

up: ## Start local services and wait for the Keycloak realm
	docker compose up -d --wait --wait-timeout 90
	curl --fail --silent --show-error --retry 30 --retry-all-errors --retry-delay 1 --max-time 2 http://127.0.0.1:8180/realms/aml-local/.well-known/openid-configuration > /dev/null

down: ## Stop them and keep the data
	docker compose down

check: ## Formatting, linting and tests, as CI runs them
	uv run ruff format --check .
	uv run ruff check .
	uv run python scripts/check_secrets.py
	uv run pytest -q
	uv run python -m aml_phase1.evaluation --seed 2026

check-dashboard: ## Dashboard typecheck, unit tests and production build, as CI runs them
	cd apps/dashboard && npm ci && npm run check

api: ## Serve the API on 127.0.0.1:8000 with the seeded demo cases (needs make up)
	uv run python -m aml_api --demo

dashboard: ## Serve the dashboard on localhost:3000 (needs make api)
	cd apps/dashboard && npm install && npm run dev

format: ## Apply formatting
	uv run ruff format .

evaluate-m1: ## Run the deterministic Phase 1 M1 evaluation
	uv run python -m aml_phase1.evaluation --seed 2026

rehearse: ## Run a deterministic model-free agent-planning rehearsal
	uv run python scripts/rehearse.py

secrets-check: ## Check local secret-file hygiene without reading values
	uv run python scripts/check_secrets.py
