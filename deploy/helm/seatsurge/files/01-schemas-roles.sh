#!/usr/bin/env bash
# Runs once, on the first start of an empty data volume (docker-entrypoint-initdb.d).
# Creates one schema per service and one login role per service that can use only its own schema.
# Passwords come from env vars and are passed to psql as variables, so they are quoted
# safely (:'var') and never pasted into SQL text.
set -euo pipefail

: "${AUTH_DB_PASSWORD:?AUTH_DB_PASSWORD is required}"
: "${CATALOG_DB_PASSWORD:?CATALOG_DB_PASSWORD is required}"
: "${BOOKING_DB_PASSWORD:?BOOKING_DB_PASSWORD is required}"
: "${HELLO_DB_PASSWORD:?HELLO_DB_PASSWORD is required}"

psql --no-psqlrc -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v db="$POSTGRES_DB" \
  -v auth_pw="$AUTH_DB_PASSWORD" \
  -v catalog_pw="$CATALOG_DB_PASSWORD" \
  -v booking_pw="$BOOKING_DB_PASSWORD" \
  -v hello_pw="$HELLO_DB_PASSWORD" <<'SQL'
-- Nobody gets anything by default: no implicit CONNECT, no use of the public schema.
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;

-- One role per service. NOSUPERUSER/NOCREATEDB/NOCREATEROLE are the defaults; stated for clarity.
CREATE ROLE auth_svc    LOGIN PASSWORD :'auth_pw'    NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE catalog_svc LOGIN PASSWORD :'catalog_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE booking_svc LOGIN PASSWORD :'booking_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE;
-- Template service: may connect (for /readyz) but owns no schema and can read no data.
CREATE ROLE hello_svc   LOGIN PASSWORD :'hello_pw'   NOSUPERUSER NOCREATEDB NOCREATEROLE;

GRANT CONNECT ON DATABASE :"db" TO auth_svc, catalog_svc, booking_svc, hello_svc;

-- Each service owns its schema, so it can run its own Alembic migrations there.
-- No other role has USAGE on it, so cross-schema reads fail with "permission denied".
CREATE SCHEMA auth    AUTHORIZATION auth_svc;
CREATE SCHEMA catalog AUTHORIZATION catalog_svc;
CREATE SCHEMA booking AUTHORIZATION booking_svc;

-- Unqualified names resolve to the service's own schema first, then public (for extension types and
-- operators such as citext). Service roles have USAGE but not CREATE on public, so they cannot add objects there.
ALTER ROLE auth_svc    SET search_path = auth, public;
ALTER ROLE catalog_svc SET search_path = catalog, public;
ALTER ROLE booking_svc SET search_path = booking, public;
ALTER ROLE hello_svc   SET search_path = '';

-- Extensions the services will need (installed by the superuser, used inside each schema).
CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;
GRANT USAGE ON SCHEMA public TO auth_svc, catalog_svc, booking_svc;
SQL

echo "seatsurge init: schemas auth/catalog/booking and roles *_svc created"
