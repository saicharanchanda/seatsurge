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

.PHONY: help env sync up down nuke ps logs migrate seed admin test-env test test-unit test-integration lint fmt frontend-deps e2e up-obs obs-down obs-check dashboards scan loadtest helm-check kind-up kind-down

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

up-obs: .env ## Core + observability (Alloy, Prometheus, Loki, Tempo, Grafana :3000) with tracing on
	OTEL_ENABLED=true $(COMPOSE) --profile core --profile obs up -d --build --wait
	@$(MAKE) migrate
	@echo "Grafana http://localhost:3000   Prometheus http://localhost:9090   Alloy http://localhost:12345"

obs-down: .env ## Stop only the observability stack and turn tracing off again (keeps its data)
	$(COMPOSE) --profile obs stop alloy prometheus loki tempo grafana
	$(COMPOSE) --profile core up -d --wait

obs-check: ## promtool: validate Prometheus config + alert rules and run the rule unit tests (Docker)
	@bash scripts/obs-check.sh

dashboards: ## Regenerate Grafana dashboard JSON from scripts/gen_dashboards.py
	$(UV) run --all-packages python scripts/gen_dashboards.py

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

seed: .env ## Load Hyderabad demo venues/events/shows; `make seed reset=1` replaces existing catalog data
	$(COMPOSE) --profile core run --rm --no-deps -T catalog python -m app.seed $(if $(reset),--reset,)

admin: .env ## Create or promote an admin: make admin email=you@example.com (prompts for the password)
	@if [ -z "$${email:-}" ]; then echo "Usage: make admin email=<address>" >&2; exit 1; fi
	@# Terminal: allocate a TTY for the hidden prompt (through winpty under Git Bash's mintty).
	@# Piped stdin: no TTY, the CLI reads one line. The email reaches the shell as an environment
	@# variable, so the shell quotes it; make never pastes it into the command line.
	@prefix=""; tty="-T"; \
	if [ -t 0 ] && [ -t 1 ]; then \
	  tty=""; \
	  if [ -n "$${MSYSTEM:-}" ] && command -v winpty >/dev/null 2>&1; then prefix="winpty"; fi; \
	fi; \
	$$prefix $(COMPOSE) --profile core run --rm --no-deps $$tty auth python -m app.cli create-admin --email "$$email"

# --- quality -------------------------------------------------------------------

# Each service has a top-level `app` package, so pytest and mypy run once per package, each in its
# own process with that package's config. Exit code 5 = "no tests selected" (e.g. no integration tests).
define run_per_package
	@for pkg in $(PY_PACKAGES); do \
	  echo "==> $(1) [$$pkg]"; \
	  $(UV) run --all-packages --directory "$$pkg" $(1) || { rc=$$?; [ $$rc -eq 5 ] || exit $$rc; }; \
	done
endef

test-env: .env ## Create/migrate the isolated test database and RabbitMQ vhost (needs `make up`)
	@bash scripts/test-env.sh

test: test-env ## Unit + integration tests (integration needs `make up`), frontend vitest
	$(call run_per_package,pytest)
	@echo "==> vitest [frontend]"
	@cd frontend && npm run --silent test

test-unit: ## Unit tests only (no containers needed)
	$(call run_per_package,pytest -m 'not integration')
	@cd frontend && npm run --silent test

test-integration: test-env ## Integration tests against the running stack
	$(call run_per_package,pytest -m integration)

lint: ## ruff (lint + format check), mypy; frontend eslint + prettier + tsc
	$(UV) run --all-packages ruff check .
	$(UV) run --all-packages ruff format --check .
	$(call run_per_package,mypy)
	@echo "==> eslint + prettier + tsc [frontend]"
	@cd frontend && npm run --silent lint && npm run --silent typecheck

fmt: ## Auto-format and auto-fix lint issues
	$(UV) run ruff format .
	$(UV) run ruff check --fix .
	cd frontend && npm run --silent format

frontend-deps: ## Install the frontend's locked npm dependencies (npm ci)
	cd frontend && npm ci --no-audit --no-fund

e2e: .env ## Playwright happy path (official image) against the running stack; payments forced to succeed
	@bash scripts/e2e.sh

scan: .env ## Security scans in Docker: gitleaks (history), Trivy (all images, fails on CRITICAL in ours), ZAP baseline
	@bash scripts/scan.sh

loadtest: .env ## k6 flash sale: 1,000 users, 100 seats, then SQL proof of no double sale (replicas=3 to scale booking)
	@REPLICAS=$(or $(replicas),1) bash scripts/loadtest.sh

# --- kubernetes (Phase 8) -----------------------------------------------------------

helm-check: ## Helm chart: helm lint + kubeconform on the rendered manifests (Docker, no cluster needed)
	@bash scripts/helm-check.sh

kind-up: .env ## kind cluster + ingress-nginx + metrics-server, install the chart, seed, smoke test (needs kind, kubectl, helm)
	@bash scripts/kind-up.sh

kind-down: ## Delete the kind cluster
	kind delete cluster --name seatsurge
