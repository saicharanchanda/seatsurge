# SeatSurge — development log

One entry per step: when, what, commit, how it was verified. Newest phase at the bottom.
"make lint test green" means ruff (lint + format check) and mypy strict on every package, and every
package's pytest suite (unit + integration against the running stack) passed.

## Phase 3 — Booking (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 00:40 | ADR-0005: Lua holds, idempotency per user on the booking row, outbox + relay, availability cache | `c18a17c` | review |
| 00:55 | `libs/common`: shared RabbitMQ topology (exchange, worker queue, TTL retry queues, DLQ), connect retry; blocking Redis pool (200 parallel requests hit "Too many connections" with the default pool) | `7759bcd` | make lint test green |
| 01:00 | Booking service: holds (one Lua script, all-or-nothing), release, confirm (one transaction: booking + seats + outbox), availability (DB + Redis, 1 s cache), my bookings, admin list; relay process (`uvicorn app.relay:app`, publisher confirms, SKIP LOCKED); compose `booking` + `booking-relay`; migration 0001 | `786b7d9` | `alembic check` = no drift; make lint test green |
| 01:05 | Tests (34): 200 parallel holds → exactly 1 wins; 60 overlapping holds never share a seat; 50 parallel confirms with Redis bypassed → SQL shows no seat sold twice; idempotent replay, concurrent replays, key reuse 409, expiry, ownership, CSRF; relay: confirms + marks, failure leaves rows pending, killed mid-publish keeps row, two relays never publish one row twice. `make test-env` creates an isolated `seatsurge_test` DB + RabbitMQ vhost so the stack's relay never sees test rows | `7e70b58` | make lint test green (152 tests) |
| 01:15 | `scripts/booking-demo.sh`; architecture, roadmap, standards updated | see below | demo against the live stack: race → 201/409, confirm 201, replay same id, key reuse 409, sold seat 409, other user 404, availability held→booked; RabbitMQ queue `worker.booking-created` holds the event, outbox 0 unpublished |

## Phase 4 — Worker (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 01:20 | ADR-0006: TTL retry queues + DLQ, status-guarded idempotency, payment outside the transaction, worker uses the booking schema (dedicated `worker_svc` role deferred: needs a new secret in `.env`) | `c26dccd` | review |
| 01:25 | Booking migration 0002 `tickets`; ticket in booking responses | `96425d2` | make lint test green; `alembic upgrade` 0001 → 0002 on the stack |
| 01:35 | Worker service: consumer (manual ack, prefetch, retries 1 s/5 s/25 s, DLQ, poison → DLQ), payment simulator (latency, decline rate, error rate), confirm + ticket / fail + release seats, expiry sweeper (SKIP LOCKED), graceful drain; compose `worker`. 21 tests: schema contract, success, decline releases seats, duplicate no-op, unknown → poison, sweeper, end to end over RabbitMQ, retry then success, poison → DLQ, max attempts → DLQ, duplicate message no-op, shutdown finishes the in-flight message | `1a234c5` | make lint test green (174 tests); `booking-demo.sh` on the stack → CONFIRMED with ticket code |

## Phase 5 — Frontend (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 02:00 | Test fix: random ticket code (the test DB keeps rows between runs) | see `git log` | make test green |
| 02:05 | React app: auth (cookie session, CSRF token in memory, `/me` on reload, safe `next` redirect), events + filters + pagination, event detail, show page with SVG seat map (states, category colours, legend, keyboard), hold countdown, checkout with one Idempotency-Key per hold, booking status polling, my bookings, admin forms (lazy-loaded). Bug found while testing: seats were clickable before availability loaded, so a held seat could be "selected" and then silently dropped; the seat map now waits for availability | see `git log` | 15 vitest tests; eslint/prettier/tsc clean; checked in a browser against the stack |
| 02:10 | Image: node build → `nginx-unprivileged` slim (30 MB), read-only, Traefik `PathPrefix(/)` priority 1 | see `git log` | `curl /` 200, deep link `/shows/x` 200 (SPA fallback), `/api/*` still routed |
| 02:15 | `make e2e`: Playwright image on the edge network (localhost forwarder so the `Secure` cookie works over HTTP), worker temporarily at decline/error rate 0 | see `git log` | e2e passed: signup → seat → hold → pay → CONFIRMED with ticket code → listed in My bookings; worker restored to `PAYMENT_DECLINE_RATE=0.1` |

## Phase 6 — Observability (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 09:30 | Tracing in `libs/common` (OTLP/HTTP → Alloy; FastAPI, SQLAlchemy, Redis, httpx, aio-pika), RED histogram `http_server_request_duration_seconds{method,route,status}` in the shared middleware, outbox `traceparent` → relay PRODUCER span → worker CONSUMER span. `/metrics` added to auth and hello. Found: the SQLAlchemy instrumentation silently skips SQLAlchemy 2.1 (version gate); `skip_dep_check` + a test that SQL spans appear | `863aa4c` | 39 common tests; Tempo shows one 29-span trace for a booking: POST /bookings (Redis, SELECT, catalog GET + its Redis, 3 INSERTs) → `booking.created publish` (relay) → `booking.created process` (worker: SELECT, UPDATE, ticket INSERT) |
| 09:45 | Compose `obs` profile + Alloy (OTLP, Docker-DNS scrape of every replica, Traefik + RabbitMQ per-queue metrics, Docker logs with trace_id as structured metadata), Prometheus rules (SLO recording, burn-rate, latency, payment lag, DLQ, outbox lag, scrape health) with promtool tests, 5 generated dashboards; frontend route no longer swallows `/api/*` (unknown API paths are 404, not the SPA) | `57effda` | `make obs-check` (13 rules, 4 tests pass); every target `up`; `scripts/check_dashboards.py`: 62 queries, 0 errors; Loki returns booking + worker lines for one trace_id; Grafana shows 5 dashboards |
| 09:50 | ADR-0007, `docs/observability.md`, 6 runbooks | `3ecf58b` | review |
