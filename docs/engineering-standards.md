# SeatSurge — Engineering standards

These are the rules every change to SeatSurge follows. They are written down so that reviews have a
shared reference and so that the reasons behind them are not lost. Changing a rule in the tech stack
needs an ADR in [`docs/adr/`](adr/).

See [architecture.md](architecture.md) for the system design and [roadmap.md](roadmap.md) for what is
built next.

## Working practices

- Work in small, verifiable steps: one roadmap item at a time, each with a concrete command that proves it
  works (`make up`, `curl …`, `make test`) and the expected output.
- Ask for confirmation before anything hard to undo: deleting volumes, rewriting migrations, force-pushing.
- When a roadmap item is done, tick it in [roadmap.md](roadmap.md) and record any decision as a short ADR
  (template in [ADR-0001](adr/0001-record-architecture-decisions.md)).
- Commit per step with [Conventional Commits](https://www.conventionalcommits.org/) messages
  (`feat(auth): …`, `fix: …`, `docs: …`, `test: …`, `build: …`).

## Development environment

- Windows 11 with Docker Desktop, or Linux/macOS with Docker. Commands, scripts and Makefile recipes must
  work in Git Bash on Windows as well as on Linux/macOS. Shell scripts find Python by sourcing
  `scripts/lib/python.sh` (python3, then python, then `py -3`) instead of hard-coding an interpreter name.
- `.gitattributes` forces LF line endings for scripts and config that run inside Linux containers.
- Tooling: Python 3.12+, `uv` for Python dependencies, Node 20+ for the frontend, `make` as the entry point.
- Keep the Compose stack split into profiles (`core`, `obs`, `tools`) so the app runs on a small laptop
  without the full observability stack.

## Tech stack (decided: don't swap without an ADR)

| Concern | Choice |
|---|---|
| Backend services | Python, **FastAPI**, Pydantic v2, SQLAlchemy 2.x (async) + asyncpg, Alembic |
| Frontend | React + TypeScript + Vite |
| Database | PostgreSQL 17 (one DB, **one schema per service**: `auth`, `catalog`, `booking`; see ADR-0002) |
| Cache / sessions / seat locks | Redis 7 (separate logical DBs per purpose) |
| Queue | RabbitMQ (booking → worker); KEDA-scalable later |
| Reverse proxy (local) | Traefik: single entry point, routes `/api/<svc>` |
| Auth | Own auth service: Argon2id hashing, server-side sessions in Redis, httpOnly cookies, CSRF (see ADR-0003) |
| Observability | OpenTelemetry SDK in every service → **Grafana Alloy** → Prometheus (metrics), Loki (logs), Tempo (traces) → Grafana |
| Tests | pytest + httpx; integration tests against real Postgres/Redis containers |
| Lint/format | ruff (lint + format), mypy (strict), eslint + prettier (frontend) |
| Load test | k6 |
| Later | Helm, Terraform (azurerm), GitHub Actions with OIDC, AKS, Key Vault + Workload Identity |

Use the latest stable versions at the time of writing and **pin them** (uv lockfile, exact image tags,
never `:latest`).

## Repository layout

```
services/
  auth/        # signup, login, logout, sessions, /me, roles
  catalog/     # venues, events, shows, seat maps: read-heavy, cached
  booking/     # seat holds (Redis locks) + bookings (Postgres txn) → publishes to RabbitMQ
  worker/      # consumes booking events: payment simulation, e-ticket, notification
  hello/       # template service: copy it to start a new one
libs/common/   # shared package: settings, logging, errors, db session, Redis, sessions, auth dependencies
frontend/      # React app
deploy/compose/          # docker-compose.yml + configs for traefik, postgres, (later) alloy, prometheus, grafana, loki, tempo
deploy/helm/             # (later) charts
infra/terraform/         # (later) Azure infra
loadtest/k6/             # flash-sale scenarios
scripts/                 # demo and helper scripts
docs/                    # architecture, roadmap, ADRs, standards, runbooks
```

Every service has the same shape:
`app/main.py`, `app/api/` (routers), `app/models/` (SQLAlchemy), `app/schemas/` (Pydantic),
`app/services/` (business logic, no FastAPI imports), `migrations/` (Alembic), `tests/`, `Dockerfile`,
`pyproject.toml`.

## Non-negotiable rules

**Correctness**
- A seat can never be sold twice. Seat hold = Redis `SET key owner NX PX <ttl>`; confirmation =
  Postgres transaction with a unique constraint on `(show_id, seat_id)` for confirmed bookings.
  The DB constraint is the final guarantee; Redis is the fast path. Never rely on Redis alone.
- Booking confirmation is **idempotent** (the client sends an `Idempotency-Key` header).
- Money is stored as integer paise, never floats.
- All schema changes go through Alembic migrations. Never edit an applied migration.

**Security** (acceptance criteria, not extras)
- No secrets in code or images. Config via env vars; `.env` is git-ignored; `.env.example` documents every var.
- Passwords: Argon2id. Session cookie: `HttpOnly; Secure; SameSite=Lax`; the session id is random 256-bit,
  stored in Redis with a TTL; rotated on login; deleted on logout.
- CSRF token required on state-changing requests from the browser.
- Rate-limit login and signup (per IP + per account); lock the account after repeated failures.
- No user enumeration: unknown email, wrong password and locked account get the same response.
- Validate all input with Pydantic; parameterised queries only (SQLAlchemy); no raw string SQL.
- Containers: multi-stage builds, slim/distroless base, **non-root user**, read-only root FS where possible,
  `HEALTHCHECK` defined.
- Security headers at the proxy (HSTS, CSP, X-Content-Type-Options, frame-ancestors).
- Each service gets its own Postgres role with access only to its own schema.

**Observability** (every endpoint, from day one)
- Structured JSON logs with `trace_id`, `span_id`, `service`, `request_id`. Never log passwords,
  session ids, tokens, or full card-like numbers.
- OTel auto-instrumentation for FastAPI, SQLAlchemy, Redis, aio-pika; trace context propagated through
  RabbitMQ messages.
- RED metrics per route plus business metrics: `bookings_confirmed_total`, `seat_hold_conflicts_total`,
  `cache_hits_total` / `cache_misses_total`, `queue_lag`.
- Every service exposes `/healthz` (liveness) and `/readyz` (checks DB/Redis/queue).

**Scalability**
- Services are stateless (all state in Postgres/Redis/RabbitMQ), so any replica can serve any request.
- Graceful shutdown: handle SIGTERM, drain in-flight requests and consumers.
- Catalog reads use cache-aside with explicit invalidation on writes.
- DB connections pooled; pool size configurable via env.

**Code quality**
- Business logic in `app/services/`, thin routers. Type hints everywhere.
- Every feature ships with tests. The seat-locking logic gets a concurrency test
  (many parallel holds on one seat → exactly one wins).
- `make lint test` must pass before a task is done.

## Common commands (keep the Makefile in sync with this list)

```
make up            # core stack: traefik, postgres, redis, rabbitmq, all services; then migrate
make up-obs        # core + observability (alloy, prometheus, grafana, loki, tempo), tracing on
make obs-down      # stop the observability stack, tracing off
make obs-check     # promtool: validate alert rules and run their unit tests
make dashboards    # regenerate Grafana dashboard JSON (scripts/gen_dashboards.py)
make down          # stop everything (keeps volumes)
make nuke          # stop + delete volumes (destroys data; needs CONFIRM=yes)
make migrate       # run Alembic migrations for all services
make seed          # load demo venues/events/shows
make admin email=… # create or promote an admin (prompts for the password; never pass it as an argument)
make test-env      # create/migrate the isolated test DB (seatsurge_test) and RabbitMQ vhost; run by make test
make test          # unit + integration tests (pytest), vitest
make lint          # ruff, mypy, eslint, prettier, tsc
make logs s=<svc>  # follow logs of one service
make frontend-deps # npm ci for the frontend (needed once for make lint/test)
make e2e           # Playwright happy path (official image) against the running stack
make loadtest      # k6 flash sale (1,000 users, 100 seats) + SQL proof; replicas=3 to scale booking
make scan          # gitleaks, Trivy (all images), ZAP baseline, in Docker
make helm-check    # helm lint + kubeconform on the rendered chart (Docker, no cluster)
make kind-up       # kind cluster + chart + smoke test (needs kind, kubectl, helm); make kind-down
```

Local URLs (via Traefik on :8080): app `http://localhost:8080`, API `http://localhost:8080/api/<svc>`,
Grafana `http://localhost:3000`, RabbitMQ UI `http://localhost:15672`, Traefik dashboard `http://localhost:8081`.
Host-side data ports (non-default so SeatSurge runs alongside other projects): Postgres `127.0.0.1:5433`,
Redis `127.0.0.1:6380`, RabbitMQ AMQP `127.0.0.1:5673`. Inside the Compose network, services use `postgres:5432` and `redis:6379`.

## Definition of done

1. Code + tests written; `make lint test` green.
2. Works in the Compose stack (`make up`), verified with a concrete command.
3. Logs, metrics and traces visible for the new behaviour (once the observability stack exists).
4. `.env.example`, `docs/roadmap.md` and, if a decision was made, an ADR updated.
5. The commit or PR description says what changed, why, and how to verify it.

## Out of scope until the roadmap says so

Helm, Terraform, AKS, CI/CD and the later-phase items in the roadmap. Don't add them early, but don't make
choices that block them (keep config 12-factor, keep images portable, no host-path assumptions).
