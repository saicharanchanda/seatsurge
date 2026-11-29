# SeatSurge — Roadmap

Work top to bottom. One item at a time. Tick `[x]` when the Definition of Done in [`docs/engineering-standards.md`](engineering-standards.md) is met.

## Phase 0 — Foundation
- [x] Repo skeleton per the `docs/engineering-standards.md` layout; `.gitignore`, `.env.example`, `Makefile`, `README.md`
- [x] `libs/common`: settings (pydantic-settings), JSON logging, error model, DB session factory, Redis client
- [x] Compose `core` profile: Traefik, Postgres 17 (init script creating schemas + per-service roles), Redis, RabbitMQ
- [x] Hello-world FastAPI service template with `/healthz`, `/readyz`, Dockerfile (multi-stage, non-root)
- [x] `make up / down / logs / lint / test` working
- [x] ADR-0002: one Postgres, schema per service

## Phase 1 — Auth & sessions
- [x] ADR-0003: how other services validate sessions
- [x] `auth.users` model + Alembic migration
- [x] Signup (validation, Argon2id), login, logout, `/me`
- [x] Redis sessions, cookie flags, session rotation, CSRF token
- [x] Login rate limiting + account lockout
- [x] Shared `current_user` / `require_role` dependency in `libs/common` (named `current_session`)
- [x] Tests: happy path, wrong password, lockout, expired session, CSRF missing

## Phase 2 — Catalog
- [x] Venues, seats, events, shows models + migrations
- [x] Public read APIs (list events, filter by city/date/category/language + pagination, event detail, show detail, seat map)
- [x] Admin write APIs (role-protected)
- [x] Cache-aside with invalidation; cache hit/miss metrics (ADR-0004)
- [x] `make seed` with realistic Hyderabad venues and events
- [x] `make admin email=…` to create or promote an admin (password prompted, never an argument)
- [x] `scripts/catalog-demo.sh`: cold read, cached read, admin edit, read after invalidation

## Phase 3 — Booking (the core)
- [x] ADR-0005: holds, idempotent confirmation, outbox
- [x] Seat holds with Redis NX+TTL (one Lua script, all-or-nothing), release, expiry
- [x] Booking confirmation: transaction, unique constraint, idempotency key
- [x] Transactional outbox + relay → RabbitMQ (publisher confirms, SKIP LOCKED, crash-safe)
- [x] Availability endpoint (DB + active holds)
- [x] My bookings + booking detail (owner only; admins see all)
- [x] **Concurrency tests:** 200 parallel holds on one seat → exactly 1 success; 50 parallel confirms on overlapping seats → no seat sold twice
- [x] `scripts/booking-demo.sh`: two users race for one seat, confirm, replay, availability

## Phase 4 — Worker
- [x] ADR-0006: retries, DLQ, idempotency, DB access
- [x] Consumer with manual ack, prefetch, TTL retry queues with backoff, dead-letter queue (poison → DLQ at once)
- [x] Payment simulator (configurable latency, decline rate, transient error rate)
- [x] Confirm / fail booking, release seats on failure, generate ticket record (code + QR payload)
- [x] Expiry sweeper: unpaid PENDING_PAYMENT → EXPIRED, seats released
- [x] Graceful shutdown (cancel consumer, drain in-flight, close); `/healthz`, `/readyz`, `/metrics`
- [x] `scripts/booking-demo.sh` follows the booking to CONFIRMED / FAILED

## Phase 5 — Frontend
- [x] React + TS + Vite, React Router, TanStack Query, Tailwind with shadcn/ui-style components, React Hook Form + Zod; dark/light aware, mobile-friendly
- [x] Auth pages (signup, login, logout) using cookie session + CSRF token kept in memory (re-fetched via `/me`)
- [x] Event list + filters + pagination, event detail, show page with interactive SVG seat map (available / held / sold / selected, category colours, price legend, keyboard accessible)
- [x] Hold timer, checkout (Idempotency-Key per hold), booking status polling, "My bookings" with ticket codes
- [x] Admin pages (create venue / event / show)
- [x] Production image: multi-stage → static files on unprivileged nginx (30 MB); Traefik serves it at `/`
- [x] eslint + prettier + tsc in `make lint`, vitest in `make test`; Playwright happy path as `make e2e` (official image)

## Phase 6 — Observability
- [x] ADR-0007: observability stack, metrics path, trace propagation, log labels
- [x] OTel in `libs/common` (traces; RED histogram per route template; trace_id/span_id in logs), auto-instrumented FastAPI, SQLAlchemy, Redis, httpx, aio-pika; one booking = one trace across booking → relay → worker via the outbox `traceparent`
- [x] Compose `obs` profile (`make up-obs`): Alloy, Prometheus, Loki, Tempo, Grafana (provisioned datasources with log ↔ trace links + dashboards)
- [x] Dashboards as code (`scripts/gen_dashboards.py`): Platform overview, Service RED, Booking funnel, Flash sale live, Queue & worker; `scripts/check_dashboards.py` runs every query
- [x] Prometheus alert rules + SLO burn-rate alerts, unit-tested with promtool (`make obs-check`)
- [x] Runbooks in `docs/runbooks/` for each alert; `docs/observability.md` (dashboards, request_id → trace)

## Phase 7 — Hardening & scale proof
- [x] Security headers (strict CSP, COOP, frame/nosniff/referrer/permissions) + rate limits at Traefik (auth per IP; holds per session); container hardening review (app containers: non-root, read-only root FS, `cap_drop: ALL`, no-new-privileges, memory limits; data stores and obs: no-new-privileges + memory limits, as they need writable storage)
- [x] Slim service images (<150 MB): Alpine + trimmed Python in `scratch`, stripped extensions, explicit uvicorn extras: 336–349 MB → 116–122 MB; frontend 26 MB
- [x] Local security scans in Docker (`make scan`): gitleaks (history), Trivy (every image; fails on CRITICAL in ours), ZAP baseline; ruff `S` (bandit) rules in `make lint`. Results: [docs/results/security.md](results/security.md)
- [x] k6 flash-sale scenario (`make loadtest`: 1,000 virtual users, 100 seats, 10 s ramp; 1 vs 3 booking replicas). Results: [docs/results/flash-sale.md](results/flash-sale.md) (Grafana screenshots still to take: see docs/observability.md)
- [x] Verify zero double bookings after the load test (SQL check, run by `make loadtest`): 0 in every run
- [x] Failure drills: kill Redis, kill worker, restart Postgres, stop relay → [docs/results/failure-drills.md](results/failure-drills.md); 3 bugs found and fixed
- [ ] Failure drills not yet run: slow Postgres (latency injection), RabbitMQ down
- [ ] Profile booking under load (≈40 req/s per busy process is low; see flash-sale.md)
- [ ] Security review follow-ups (Low, from the Phase 1 review of `services/auth` + `libs/common`):
  - [x] Role changes take effect immediately: `make admin` promotion ends the user's sessions (the only path that changes a role)
  - [x] Per-user session index (`user_sess:<user_id>`) + `POST /api/auth/sessions/revoke-all` ("log out everywhere")
  - [ ] Per-service Redis ACL users: only auth may write `sess:*`; other services get `GETEX`/`EXPIRE` only (ADR-0003 safeguard 4). Needs new per-service Redis passwords in `.env`
  - [x] uvicorn trusts `X-Forwarded-For` only from Traefik's fixed address (`FORWARDED_ALLOW_IPS`)
  - [x] `/docs`, `/redoc`, `/openapi.json` disabled outside `ENVIRONMENT=local`
  - [x] `/readyz`, `/metrics` and API docs not routed by Traefik (404 publicly)
  - [x] Origin allow-list check on `/login` and `/signup`
  - [ ] Lockout and password reset should also revoke all sessions (the index makes it a one-liner; there is no password reset yet)
  - [ ] Dedicated `worker_svc` DB role with narrow grants (ADR-0006 follow-up; needs a new secret in `.env`)

## Phase 8 — Kubernetes locally (kind)
- [x] Helm umbrella chart (`deploy/helm/seatsurge`): per-service values, probes, resources, PDBs, HPA, migration hook Jobs, Ingress, restricted pod security; `make helm-check` (helm lint + kubeconform, no cluster needed) → [docs/kubernetes.md](kubernetes.md)
- [x] kind cluster config + `scripts/kind-up.sh` (ingress-nginx, metrics-server, image load, install, seed, smoke test)
- [ ] **Deploy to kind and run the smoke test: BLOCKED** (`kind` is not installed; installing it needs approval)

## Phase 9 — Azure (later)
- [ ] Terraform: VNet, AKS, ACR, Postgres Flexible Server, Key Vault, monitoring
- [ ] GitHub Actions with OIDC, scans as gates, push to ACR
- [ ] GitOps (Flux or ArgoCD), Workload Identity + Key Vault CSI, NetworkPolicies, KEDA
- [ ] Load test on AKS, cost notes, demo video

## Phase 10 — AI layer (later)
- [ ] llm-gateway service (Ollama locally / Azure OpenAI), token + cost metrics, Redis cache, fallback
- [ ] pgvector embeddings + natural-language event search
- [ ] (Bonus) incident copilot
