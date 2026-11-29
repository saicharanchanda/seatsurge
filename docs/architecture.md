# SeatSurge — Architecture

## 1. What the system does

Users browse events, pick seats for a show, hold them for a few minutes, and confirm a booking.
Payment is simulated; on success the user receives an e-ticket. Admins create venues, events and shows.

The interesting part is the **flash sale**: a popular show opens and thousands of users try to grab
the same few hundred seats at the same moment. The system must stay up, stay fast, and never
double-sell a seat.

## 2. Components

```
                         Browser (React)
                               │
                     Traefik  :8080  (TLS later, security headers, rate limits)
          ┌──────────────┬─────┴────────┬────────────────┐
          │              │              │                │
     frontend       auth-svc       catalog-svc      booking-svc ──publish──► RabbitMQ ──► worker
                       │              │                │                                 │
                       │          cache-aside       seat holds                     payment sim,
                       │              │             (Redis NX+TTL)                 e-ticket, notify
                       ▼              ▼                ▼                                 │
                    Redis  ◄──────────┴────────────────┘                                 │
              db0 sessions · db1 cache · db2 seat locks · db3 rate limits                │
                       │                                                                 │
                 PostgreSQL  (schemas: auth · catalog · booking)  ◄──────────────────────┘

  Every service ──OTLP──► Grafana Alloy ──► Prometheus (metrics) · Loki (logs) · Tempo (traces) ──► Grafana
```

| Service | Responsibility | Owns data | Talks to |
|---|---|---|---|
| auth | signup, login, logout, `/me`, roles; the only session writer (ADR-0003) | `auth.users` (incl. lockout state); sessions in Redis db0; rate-limit counters in Redis db3 | Postgres, Redis |
| catalog | venues, events, shows, seat maps, availability view | `catalog.*` | Postgres, Redis db1 (cache) |
| booking | hold seats, release, confirm, availability, my bookings; outbox relay process (ADR-0005) | `booking.bookings`, `booking.booking_seats`, `booking.outbox`; holds in Redis db2 | Postgres, Redis db2, RabbitMQ (relay only), catalog internal `GET /shows/{id}` |
| worker | process `booking.created` events: payment simulation, confirm/fail, tickets, expiry sweep | updates booking status, `booking.tickets` | RabbitMQ, Postgres, Redis db2 |
| frontend | UI | — | APIs via Traefik |

Other services validate sessions by reading them from Redis db0 through a shared `libs/common` dependency
(ADR-0003). ADR-0002 records the one-database, schema-per-service decision.
Booking never reads catalog tables: it calls catalog's internal `GET /shows/{id}` (ADR-0005).

## 3. Core flows

### Login
1. `POST /api/auth/login` with email + password → rate-limit check (Redis db3) → Argon2id verify.
2. On success: create a random session id, store `{user_id, roles, csrf}` in Redis with TTL (e.g. 8h, sliding).
3. Set the cookie `sid` (HttpOnly, Secure, SameSite=Lax) and return a CSRF token for the SPA to send in `X-CSRF-Token`.
4. On failure: increment the counter; after N failures, lock the account for M minutes. The response is the
   same for "no such user" and "wrong password".

### Hold → confirm (the critical path)
1. `POST /api/booking/holds {show_id, seat_ids[]}` (≤ 10 seats, one active hold per user per show)
   - Validate the show (scheduled, in the future) and the seats (part of its venue) via catalog.
   - One Lua script, atomically: if any `seat:{show}:{seat}` key exists, return the taken seats and write
     nothing (`409`); otherwise `SET … {hold_id} PX 300000` on every seat and record the hold. No partial
     holds and nothing to roll back.
   - Then check Postgres for seats already sold (release the hold and `409` if any). Return `hold_id` + `expires_at`.
2. `POST /api/booking/bookings {hold_id}` with an `Idempotency-Key` header
   - Verify that the hold still belongs to this user and hasn't expired.
   - One Postgres transaction: insert `bookings` (status `PENDING_PAYMENT`) + `booking_seats`,
     which carries a **unique constraint `(show_id, seat_id)`**, + an `outbox` row.
   - On commit, release the Redis locks (the seats are now taken in the DB).
   - Same key + same body → the stored booking (201, `Idempotent-Replayed: true`); different body → `409`.
3. The outbox relay (`booking-relay`, same image) publishes `booking.created` to RabbitMQ with publisher
   confirms, claiming rows with `FOR UPDATE SKIP LOCKED` so several relays can run (transactional outbox, so
   the database and the queue can't disagree; delivery is at-least-once).
4. The worker (ADR-0006) simulates payment (configurable latency, decline and error rates), then marks the
   booking `CONFIRMED` and issues a ticket, or marks it `FAILED` and deletes its `booking_seats` rows so the
   seats can be sold again. It acts only if the booking is still `PENDING_PAYMENT`, so duplicates are no-ops.
   Transient errors are retried through TTL retry queues (1 s, 5 s, 25 s, …); after `WORKER_MAX_ATTEMPTS`, or
   at once for a malformed message, the message goes to the dead-letter queue.
5. An expiry sweeper in the worker turns `PENDING_PAYMENT` bookings older than `PENDING_PAYMENT_TIMEOUT_S`
   into `EXPIRED` and frees their seats.

Why both Redis and Postgres: Redis absorbs the stampede cheaply and gives instant feedback; the
Postgres unique constraint is the source of truth that makes double-selling impossible even if Redis
misbehaves.

### Catalog read
Cache-aside: `GET show:{id}` from Redis db1, falling back to Postgres and then `SETEX` with a TTL. Admin writes
invalidate the keys. Seat availability comes from booking (DB + active holds) and has a very short TTL.

## 4. Data model (initial)

```
auth.users(id uuid pk, email citext unique, password_hash, role, failed_login_count, locked_until, created_at, updated_at)
catalog.venues(id, name, city, address)
catalog.seats(id, venue_id, section, row, number, category)   -- the physical seat map
catalog.events(id, title, category, description, language, duration_min)
catalog.shows(id, event_id, venue_id, starts_at, price_by_category jsonb, status)
booking.bookings(id, user_id, show_id, status, amount_paise, idempotency_key, request_hash, created_at, updated_at,
                 UNIQUE(user_id, idempotency_key))
booking.booking_seats(booking_id, seat_id, show_id, category, label, price_paise, UNIQUE(show_id, seat_id))
booking.outbox(id bigserial, aggregate_id, type, payload jsonb, headers jsonb, created_at, published_at)
booking.tickets(booking_id pk, code unique, qr_payload, issued_at)                -- written by the worker
```

## 5. Security model

| Layer | Control |
|---|---|
| Edge | Traefik: strict CSP + COOP/COEP/CORP, HSTS (with TLS), X-Frame-Options, nosniff, 1 MiB body limit; rate limits (auth per IP, holds per session); `/readyz`, `/metrics` and API docs not routed; TLS later via cert-manager |
| Identity | Argon2id, server-side sessions, cookie flags, CSRF, lockout, session rotation, Origin allow-list on login/signup, "log out everywhere" (per-user session index) |
| Authorization | Role check (`user`, `admin`) in a shared dependency; role changes end the user's sessions; users only see their own bookings |
| Data | Per-service Postgres roles scoped to their own schema; no superuser in app config |
| Secrets | `.env` locally (git-ignored, gitleaks-checked) → Azure Key Vault + Workload Identity on AKS |
| Containers | non-root, Alpine/`scratch` runtime without pip or build tools, read-only root FS, `cap_drop: ALL`, no-new-privileges, memory limits |
| Resilience | dependency outages → 503 + Retry-After; 8 s request deadline; outbox + retries keep bookings safe through Redis/Postgres/relay/worker failures ([failure drills](results/failure-drills.md)) |
| Supply chain | `make scan`: gitleaks, Trivy, ZAP baseline locally ([results](results/security.md)); Checkov + CI gates on Azure later; pinned dependencies and image tags |
| Network (AKS) | NetworkPolicies: only the services can reach the DB, only booking and worker can reach RabbitMQ |

## 6. Observability model

Details, dashboards and the request_id → trace walkthrough: [observability.md](observability.md), ADR-0007.

- **Traces:** one booking produces a single trace spanning booking → Postgres → Redis → catalog → relay →
  RabbitMQ → worker (the confirm request's `traceparent` travels in the outbox row and the message headers).
- **Metrics:** RED per route, Postgres pool usage, Redis latency, queue depth, business counters.
- **Logs:** JSON to stdout, collected by Alloy into Loki, correlated to traces through `trace_id`.
- **Dashboards:** Platform overview, per-service RED, Booking funnel, Flash-sale live view.
- **SLOs (draft):** availability of `/bookings` ≥ 99.5%; p95 confirm latency < 500 ms;
  payment processing lag < 30 s. Burn-rate alerts are defined in Prometheus rules.

## 7. Scaling model

| Component | Local | AKS (later) |
|---|---|---|
| API services | `docker compose --scale` | HPA on CPU / RPS |
| worker | scale manually | KEDA on RabbitMQ queue length |
| Nodes | — | cluster autoscaler |
| Postgres | container | Azure Flexible Server (PITR backups) |
| Redis | container | in-cluster with persistence, or Azure Managed Redis |

## 8. Later: AI layer (not now)

An internal **llm-gateway** service: provider-agnostic (Ollama locally, Azure OpenAI on Azure), rate limits,
token and cost metrics, Redis response cache, fallback. It powers natural-language event search using
**pgvector** in the existing Postgres. A possible bonus is an incident copilot that summarises alerts using Loki/Tempo data.
