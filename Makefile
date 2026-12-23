SHELL := /bin/bash
.DEFAULT_GOAL := help

UV ?= uv
PNPM ?= pnpm
COMPOSE ?= docker compose
CONFIG ?= demo-hybrid
DATASET ?= evals/datasets/rattle-notes-v1.jsonl
EVAL_ARGS ?=
M2_EVAL_ARGS ?=
ABLATION_ARGS ?=
SEED_ARGS ?=

.PHONY: help setup lint test typecheck web-build check up down logs ps smoke test-integration eval eval-fast eval-m2 eval-ablation seed demo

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

web-build: ## Build the Next.js production bundle
	cd web && $(PNPM) build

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

demo: ## Build, start, and seed the demo stack, then print the URL and access hint
	$(COMPOSE) up -d --build
	@for i in $$(seq 1 90); do \
		curl -fsS "http://127.0.0.1:$${API_PORT:-8100}/api/health" >/dev/null 2>&1 && break; \
		sleep 2; \
	done
	$(COMPOSE) exec -T api python -m app.seed $(SEED_ARGS)
	@printf 'StudyLoop demo is ready at http://127.0.0.1:$${WEB_PORT:-3100}\n'
	@printf 'Default access code: studyloop-demo (set DEMO_ACCESS_CODE to change it; see README).\n'

seed: ## Seed (idempotently) the demo notebook and corpus into the running API
	$(COMPOSE) exec -T api python -m app.seed $(SEED_ARGS)

test-integration: ## Run DB-backed tests against the Compose database
	./scripts/test-integration.sh

eval: ## Run an evaluation config against Compose Postgres (CONFIG=demo-hybrid; EVAL_ARGS="--split dev --out ...")
	cd backend && PYTHONPATH=.. $(UV) run python -m evals.run \
		--config ../evals/configs/$(CONFIG).json \
		--dataset ../$(DATASET) $(EVAL_ARGS)

eval-fast: ## Run the offline structural evaluation (no database, no network)
	cd backend && PYTHONPATH=.. $(UV) run python -m evals.fast $(EVAL_ARGS)

eval-m2: ## Run the M2 study-harness eval suite against Compose Postgres (demo provider, offline)
	cd backend && PYTHONPATH=.. STUDYLOOP_ACCESS_CODE="$${STUDYLOOP_ACCESS_CODE:-$${DEMO_ACCESS_CODE:-studyloop-demo}}" $(UV) run python -m evals.m2 \
		--out ../evals/reports/m2-harness-demo.json $(M2_EVAL_ARGS)

eval-ablation: ## Run the offline M3 ablation table (keyless demo provider)
	cd backend && PYTHONPATH=.. $(UV) run python -m evals.ablation \
		--out ../evals/reports/m3-ablation.json $(ABLATION_ARGS)
