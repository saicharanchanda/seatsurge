#!/usr/bin/env bash
# Prepare isolated test resources inside the running stack (idempotent, safe to run every time):
#   - Postgres database seatsurge_test with the same schemas and roles as the main database, migrated to head
#   - RabbitMQ vhost seatsurge-test
# Integration tests that write events (booking, worker) use these, so the stack's own relay and worker never
# see test rows or messages, and tests never see the stack's. Run via `make test` (or `make test-env`).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

COMPOSE=(docker compose --env-file .env -f deploy/compose/docker-compose.yml --profile core)
TEST_DB=seatsurge_test
TEST_VHOST=seatsurge-test

# Superuser over the container's local socket (trust auth inside the container; no password needed).
"${COMPOSE[@]}" exec -T postgres sh -c "psql -qAt -U \"\$POSTGRES_USER\" -d postgres -c \"SELECT 1 FROM pg_database WHERE datname = '$TEST_DB'\" | grep -q 1 || psql -q -U \"\$POSTGRES_USER\" -d postgres -c 'CREATE DATABASE $TEST_DB'"
"${COMPOSE[@]}" exec -T postgres sh -c "PGOPTIONS=\"-c client_min_messages=warning\" psql -q -v ON_ERROR_STOP=1 -U \"\$POSTGRES_USER\" -d $TEST_DB" <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE seatsurge_test TO auth_svc, catalog_svc, booking_svc;
CREATE SCHEMA IF NOT EXISTS auth    AUTHORIZATION auth_svc;
CREATE SCHEMA IF NOT EXISTS catalog AUTHORIZATION catalog_svc;
CREATE SCHEMA IF NOT EXISTS booking AUTHORIZATION booking_svc;
CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;
GRANT USAGE ON SCHEMA public TO auth_svc, catalog_svc, booking_svc;
SQL

for svc in $(ls services/*/alembic.ini | cut -d/ -f2); do
  "${COMPOSE[@]}" run --rm --no-deps -T -e DB_NAME="$TEST_DB" -e LOG_LEVEL=WARNING "$svc" alembic upgrade head >/dev/null
done

"${COMPOSE[@]}" exec -T rabbitmq sh -c "rabbitmqctl -q list_vhosts | grep -qx '$TEST_VHOST' || rabbitmqctl -q add_vhost '$TEST_VHOST'; rabbitmqctl -q set_permissions -p '$TEST_VHOST' \"\$RABBITMQ_DEFAULT_USER\" '.*' '.*' '.*'"
echo "test env ready: database $TEST_DB, vhost $TEST_VHOST"
