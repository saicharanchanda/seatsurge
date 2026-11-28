#!/usr/bin/env bash
# Browser end-to-end test (frontend/e2e) in the official Playwright image, against the running stack.
#   make up && make seed && make e2e
#
# The container joins the Compose edge network and reaches Traefik as traefik:8080. The session cookie is
# `Secure`, which browsers only accept over plain HTTP on localhost, so e2e/forward.mjs forwards
# localhost:8080 inside the container to traefik:8080.
#
# For the duration of the run the worker is recreated with PAYMENT_DECLINE_RATE=0 and PAYMENT_ERROR_RATE=0
# (the test expects CONFIRMED), then recreated again with the configured rates.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

PLAYWRIGHT_IMAGE=mcr.microsoft.com/playwright:v1.65.1-noble
COMPOSE=(docker compose --env-file .env -f deploy/compose/docker-compose.yml --profile core)

[ -d frontend/node_modules ] || (cd frontend && npm ci --no-audit --no-fund)

restore_worker() { "${COMPOSE[@]}" up -d --wait worker >/dev/null 2>&1 || true; }
trap restore_worker EXIT
PAYMENT_DECLINE_RATE=0 PAYMENT_ERROR_RATE=0 "${COMPOSE[@]}" up -d --wait worker >/dev/null

# Windows (Git Bash) needs a Windows path for the bind mount; elsewhere pwd is fine.
FRONTEND=$(cd frontend && (pwd -W 2>/dev/null || pwd))
MSYS_NO_PATHCONV=1 docker run --rm --network seatsurge_edge --ipc=host \
  -v "$FRONTEND:/work" -w /work "$PLAYWRIGHT_IMAGE" \
  sh -c 'node e2e/forward.mjs & sleep 1; npx playwright test'
