# SeatSurge — developer entry point. Runs in Git Bash on Windows, and on Linux/macOS.
# Keep in sync with "Common commands" in docs/engineering-standards.md.

SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

UV      ?= uv
COMPOSE := docker compose --env-file .env -f deploy/compose/docker-compose.yml
# Python packages with their own tests and type-checking: libs/common + every service.
PY_PACKAGES := libs/common $(patsubst %/pyproject.toml,%,$(wildcard services/*/pyproject.toml))
# Services with Alembic migrations (have an alembic.ini).
MIGRATED_SERVICES := $(patsubst services/%/alembic.ini,%,$(wildcard services/*/alembic.ini))

.PHONY: help env sync up up-obs down nuke ps logs migrate seed test test-unit test-integration lint fmt loadtest

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

# --- setup -------------------------------------------------------------------

.env:
	@echo "ERROR: .env not found. Create it with:  cp .env.example .env  (then edit CHANGE_ME values)" >&2
	@exit 1

env: .env ## Check that .env exists

sync: ## Install/refresh Python deps from uv.lock into .venv
	$(UV) sync --all-packages --frozen

# --- stack -------------------------------------------------------------------

up: .env ## Start core stack (traefik, postgres, redis, rabbitmq, services), wait until healthy, migrate
	$(COMPOSE) --profile core up -d --build --wait
	@$(MAKE) migrate

up-obs: .env ## Start core + observability stack (Phase 6)
	@echo "up-obs: not implemented yet (observability stack lands in Phase 6)"

down: .env ## Stop everything (keeps volumes)
	$(COMPOSE) --profile '*' down

nuke: .env ## Stop everything AND delete volumes (needs CONFIRM=yes)
	@if [ "$${CONFIRM:-}" != "yes" ]; then echo "This deletes all data volumes. Re-run: make nuke CONFIRM=yes" >&2; exit 1; fi
	$(COMPOSE) --profile '*' down -v

ps: .env ## Show stack status
	$(COMPOSE) --profile '*' ps

logs: .env ## Follow logs of one service: make logs s=<svc>
	@if [ -z "$${s:-}" ]; then echo "Usage: make logs s=<service>" >&2; exit 1; fi
	$(COMPOSE) --profile '*' logs -f --tail=200 $(s)

# --- data ----------------------------------------------------------------------

migrate: .env ## Run Alembic migrations for every service that has them (in its own image, as its own DB role)
	@for svc in $(MIGRATED_SERVICES); do \
	  echo "==> alembic upgrade head [$$svc]"; \
	  $(COMPOSE) --profile core run --rm --no-deps -T $$svc alembic upgrade head; \
	done

seed: ## Load demo venues/events/shows (Phase 2)
	@echo "seed: not implemented yet (catalog seed data arrives in Phase 2)"

# --- quality -------------------------------------------------------------------

# Each service has a top-level `app` package, so pytest and mypy run once per package, each in its
# own process with that package's config. Exit code 5 = "no tests selected" (e.g. no integration tests).
define run_per_package
	@for pkg in $(PY_PACKAGES); do \
	  echo "==> $(1) [$$pkg]"; \
	  $(UV) run --all-packages --directory "$$pkg" $(1) || { rc=$$?; [ $$rc -eq 5 ] || exit $$rc; }; \
	done
endef

test: ## Unit + integration tests (integration needs `make up`)
	$(call run_per_package,pytest)

test-unit: ## Unit tests only (no containers needed)
	$(call run_per_package,pytest -m 'not integration')

test-integration: ## Integration tests against the running stack
	$(call run_per_package,pytest -m integration)

lint: ## ruff (lint + format check), mypy; eslint once the frontend exists
	$(UV) run --all-packages ruff check .
	$(UV) run --all-packages ruff format --check .
	$(call run_per_package,mypy)

fmt: ## Auto-format and auto-fix lint issues
	$(UV) run ruff format .
	$(UV) run ruff check --fix .

loadtest: ## k6 flash-sale scenario (Phase 7)
	@echo "loadtest: not implemented yet (k6 scenarios arrive in Phase 7)"
