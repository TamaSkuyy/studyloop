SHELL := /bin/bash
.DEFAULT_GOAL := help

UV ?= uv
PNPM ?= pnpm
COMPOSE ?= docker compose
CONFIG ?= demo-hybrid
DATASET ?= evals/datasets/rattle-notes-v1.jsonl
EVAL_ARGS ?=
M2_EVAL_ARGS ?=

.PHONY: help setup lint test typecheck check up down logs ps smoke test-integration eval eval-fast eval-m2

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "}; /^[a-zA-Z_-]+:.*## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Install backend (uv) and web (pnpm) dependencies
	cd backend && $(UV) sync
	cd web && $(PNPM) install --frozen-lockfile

lint: ## Run ruff check and format check (backend + evals)
	cd backend && $(UV) run ruff check . ../evals && $(UV) run ruff format --check . ../evals

test: ## Run offline backend and evaluation tests
	cd backend && $(UV) run pytest -m "not integration"

typecheck: ## Run TypeScript typecheck
	cd web && $(PNPM) typecheck

check: lint typecheck test eval-fast ## Run all local checks (offline)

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

eval: ## Run an evaluation config against Compose Postgres (CONFIG=demo-hybrid; EVAL_ARGS="--split dev --out ...")
	cd backend && PYTHONPATH=.. $(UV) run python -m evals.run \
		--config ../evals/configs/$(CONFIG).json \
		--dataset ../$(DATASET) $(EVAL_ARGS)

eval-fast: ## Run the offline structural evaluation (no database, no network)
	cd backend && PYTHONPATH=.. $(UV) run python -m evals.fast $(EVAL_ARGS)

eval-m2: ## Run the M2 study-harness eval suite against Compose Postgres (demo provider, offline)
	cd backend && PYTHONPATH=.. $(UV) run python -m evals.m2 \
		--out ../evals/reports/m2-harness-demo.json $(M2_EVAL_ARGS)
