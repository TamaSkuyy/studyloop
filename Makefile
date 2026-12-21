SHELL := /bin/bash
.DEFAULT_GOAL := help

UV ?= uv
PNPM ?= pnpm
COMPOSE ?= docker compose

.PHONY: help setup lint test typecheck check up down logs ps smoke test-integration

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "}; /^[a-zA-Z_-]+:.*## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Install backend (uv) and web (pnpm) dependencies
	cd backend && $(UV) sync
	cd web && $(PNPM) install --frozen-lockfile

lint: ## Run ruff check and format check
	cd backend && $(UV) run ruff check . && $(UV) run ruff format --check .

test: ## Run offline backend unit tests
	cd backend && $(UV) run pytest -m "not integration"

typecheck: ## Run TypeScript typecheck
	cd web && $(PNPM) typecheck

check: lint typecheck test ## Run all local checks

up: ## Build and start the Compose stack
	$(COMPOSE) up -d --build

down: ## Stop the Compose stack (keeps the database volume)
	$(COMPOSE) down

logs: ## Follow stack logs
	$(COMPOSE) logs -f --tail=100

ps: ## Show stack status
	$(COMPOSE) ps

smoke: ## Curl the running stack and assert expected responses
	./scripts/smoke.sh

test-integration: ## Run DB-backed tests against the Compose database
	./scripts/test-integration.sh
