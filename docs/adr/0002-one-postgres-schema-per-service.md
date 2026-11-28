# ADR-0002: One Postgres database, one schema per service

- Status: Accepted
- Date: 2026-11-28

## Context
SeatSurge has three services that own data: `auth`, `catalog` and `booking` (plus `worker`, which
writes booking status). Each service must own its data. No service should read or write another
service's tables, so they can change and scale independently. At the same time the laptop is
small (Docker gets about 4 GB of RAM), and on Azure every extra database server costs money and
needs its own backups.

## Options considered
1. **One shared schema, all tables together.** Simplest, but nothing stops `booking` from joining
   `auth.users`. The coupling is invisible until it breaks a migration.
2. **One database server per service.** Strongest isolation, but 3× the memory locally and 3× the
   Flexible Servers, backups and connection limits on Azure. Too much for this project's scale.
3. **One database, one schema per service, one login role per service.** Each role owns only its
   schema; Postgres permissions enforce the boundary.

## Decision
Option 3. Implemented in `deploy/compose/postgres/init/01-schemas-roles.sh`:

| Role | Owns schema | `search_path` | Can access |
|---|---|---|---|
| `auth_svc` | `auth` | `auth` | `auth` only |
| `catalog_svc` | `catalog` | `catalog` | `catalog` only |
| `booking_svc` | `booking` | `booking` | `booking` only |
| `hello_svc` | none | empty | nothing (it can connect, so `/readyz` works) |

- `PUBLIC` loses `CONNECT` on the database and every privilege on `public`, so a new role starts with nothing.
- Each service role **owns** its schema, so it runs its own Alembic migrations with its own credentials.
  No service ever gets the superuser.
- Cross-schema access fails with `permission denied for schema …`. This was verified when the stack was built.
- Services share data via APIs or events, never via SQL. `booking` asks `catalog` for show data.

## Consequences
- **Easier:** one Postgres container locally and one Flexible Server on Azure (one backup and PITR
  setup). Boundaries are enforced by the database, not by convention.
  Moving a service to its own server later is a dump/restore of one schema plus a new `DB_HOST`.
- **Harder:** services share one server's CPU, memory and `max_connections`. Pool sizes
  (`DB_POOL_SIZE` × replicas) must stay under the limit, and a noisy service affects the others.
  No foreign keys across schemas: references like `booking.bookings.user_id` are not enforced by the DB.
- **Later:** if migrations need more power than runtime (or runtime needs less), split each service into a
  `*_migrator` role that owns the schema and a `*_svc` role with DML grants only.
- The init script runs only on an empty volume. Changing roles or passwords afterwards needs
  `ALTER ROLE` or a `make nuke CONFIRM=yes` (data loss).
