# SeatSurge — development log

## MORNING REPORT (overnight run, 2026-11-29)

Phases 3–7 are done, and Phase 8 is done except the cluster deploy (blocked: `kind` isn't installed).
`main` is green: `make lint test` (ruff, mypy strict, eslint, prettier, tsc; 197 pytest + 15 vitest), `make e2e`,
`make obs-check`, `make helm-check`, `make scan` (no blocking findings). About 40 commits since `a0664b5`, all pushed. Every
commit is yours alone: no attribution lines.

### 1. Phases

| Phase | Status | Key commits |
|---|---|---|
| 3 Booking | ✅ Done | `786b7d9` holds (Lua) + idempotent confirm + outbox relay · `7e70b58` concurrency/relay tests · `097d59e` booking demo |
| 4 Worker | ✅ Done | `1a234c5` consumer, payment simulator, TTL retries, DLQ, sweeper, graceful drain · `96425d2` tickets |
| 5 Frontend | ✅ Done | `4342495` React app · `03c1af5` image · `14d5e91` Playwright e2e · `f72a33b` patched nginx runtime |
| 6 Observability | ✅ Done | `863aa4c` OTel + RED metrics + trace through the queue · `57effda` obs profile, dashboards, tested alerts · `3ecf58b` runbooks |
| 7 Hardening & scale | ✅ Done | `2d0a6e5` edge hardening · `edf6528` slim images · `c364395` k6 · `b67ff6a` pool fix from the load test · `30a3e07`/`5530d65`/`85ebe42` fixes from the drills · `be7a6fd`/`0d7b307` results |
| 8 Kubernetes (stretch) | 🟡 Chart done, deploy **blocked** | `f65a0c3` Helm umbrella chart + kind script · `85eefc0` docs/kubernetes.md |

Headline results:
- **No seat ever sold twice:** 1,000-user / 100-seat flash sale, SQL-verified in every run; 200 parallel
  holds on one seat → exactly 1 winner; 50 parallel confirmations with Redis bypassed → Postgres refuses every double sale.
- **Flash sale:** p95 confirm 3.45 s with 1 booking replica, 1.81 s with 3 (p95 over all requests 3.9 s → 1.2 s).
  CPU-bound on the laptop, so the 500 ms SLO is **not** met here ([flash-sale.md](results/flash-sale.md)).
- **Failure drills** (Redis kill, worker SIGKILL, Postgres restart, relay stop): no data loss, self-recovery, 3 bugs
  found and fixed ([failure-drills.md](results/failure-drills.md)).
- **Images:** 336–349 MB → 116–122 MB (Python services), 26 MB (frontend). Trivy: 0 CRITICAL/HIGH in ours.

### 2. Decisions made without you (please review)

| Decision | Where | Why / alternative |
|---|---|---|
| Holds = one Lua script (all-or-nothing), idempotency key stored on the booking row per user, relay as a separate process with publisher confirms + SKIP LOCKED, catalog read over HTTP (never its tables) | [ADR-0005](adr/0005-booking-holds-confirm-outbox.md) | Alternatives considered in the ADR |
| Worker uses the **`booking_svc`** DB role (no `worker_svc`): a new role needs a new secret in `.env`, which I must not edit | [ADR-0006](adr/0006-worker-retries-and-payment.md) | Follow-up: add `WORKER_DB_PASSWORD`, narrow grants |
| Retry via TTL retry queues 1 s / 5 s / 25 s, DLQ after 5 attempts; declines vs gateway errors are separate rates | ADR-0006 | |
| Metrics stay on prometheus_client (scraped by Alloy); OTel SDK only for traces; tracing off unless `make up-obs` | [ADR-0007](adr/0007-observability-stack.md) | Avoids two metric pipelines |
| Grafana: anonymous Viewer on 127.0.0.1, admin password `GRAFANA_ADMIN_PASSWORD` (**defaults to `admin`** since your `.env` doesn't have it) | docker-compose.yml | Add `GRAFANA_ADMIN_PASSWORD` to `.env` |
| Integration tests use a separate **`seatsurge_test`** DB + RabbitMQ vhost (`make test-env`, run by `make test`), so the stack's relay/worker never see test data | scripts/test-env.sh | |
| `auth` CLI `loadtest-sessions` creates 1,000 users + sessions directly (refuses outside `ENVIRONMENT=local/test`) | services/auth/app/cli.py | Per-IP limits make API signup of 1,000 users impossible by design |
| Edge rate limits: auth 5 req/s per IP (burst 20); holds 5 req/s **per session** (burst 10) | traefik/dynamic.yml | Per-IP would throttle a whole office NAT |
| Edge network has a fixed subnet `10.250.0.0/24`, Traefik `10.250.0.10`, and services trust `X-Forwarded-For` only from it | docker-compose.yml | Pick another subnet if it clashes with your LAN/VPN |
| 8 s request deadline in every service; Redis/Postgres outages → 503 + Retry-After | libs/common | Found by the drills |
| Images on Alpine + `scratch` runtime; `uvicorn` + `uvloop` + `httptools` instead of `uvicorn[standard]` | services/*/Dockerfile | Bytecode not precompiled (`BYTECODE=1` build arg brings it back, +~60 MB) |
| Frontend runtime: Alpine's own nginx instead of nginx-unprivileged (CRITICAL CVEs there) | frontend/Dockerfile | Switch back when nginx-unprivileged ships 1.30.7+ |
| Helm: one umbrella chart with an `apps:` map, not a subchart per service | deploy/helm | Less duplication; per-service values still independent |

### 3. BLOCKED

| Item | Error | Suggested fix |
|---|---|---|
| Deploy the chart to kind + smoke test (Phase 8) | `kind: command not found` (`kubectl` and `helm` exist in `C:\tools`). Installing software needs your OK | `winget install Kubernetes.kind`, then `make kind-up`. Read the kubectl-context warning in [kubernetes.md](kubernetes.md) first |
| Per-service Redis ACL users, `worker_svc` DB role | Both need new secrets in `.env` (not edited overnight) | Add `REDIS_<SVC>_PASSWORD` / `WORKER_DB_PASSWORD`, then I can wire ACLs and grants |

### 4. See everything working

```bash
make up && make seed                     # core stack + demo data   → app: http://localhost:8080
make admin email=you@example.com         # admin for http://localhost:8080/admin
./scripts/booking-demo.sh                # race for a seat → 201/409, confirm, replay, CONFIRMED + ticket
./scripts/auth-demo.sh ; ./scripts/catalog-demo.sh
make frontend-deps && make lint test     # 212 tests
make e2e                                 # browser: sign up → seat → pay → CONFIRMED
make up-obs                              # Grafana http://localhost:3000 (dashboards in folder "SeatSurge"),
                                         # Prometheus http://localhost:9090, Alloy http://localhost:12345
make obs-down                            # back to core only
make loadtest                            # 1,000 users, 100 seats + SQL proof; then: make loadtest replicas=3
make scan                                # gitleaks, Trivy, ZAP → scan-results/
make helm-check                          # chart lint + kubeconform
```
Guides: [observability.md](observability.md) (incl. request_id → trace), [runbooks/](runbooks/),
[results/](results/), [kubernetes.md](kubernetes.md).

### 5. Risky or uncertain

1. **Your kubeconfig's current context is an AWS EKS cluster** (`eks-practice`). I didn't touch it. `kind create cluster`
   will switch the current context to `kind-seatsurge`; `kind-up.sh` passes `--context kind-seatsurge` to every call.
2. **Latency SLO not met locally** (p95 confirm 1.8 s with 3 replicas vs 500 ms). Booking is CPU-bound at ~40 req/s per
   process, which looks too low: profiling is the next step (flash-sale.md lists candidates). The correctness claims hold.
3. **Demo data pollution in the main DB:** ~10 "Flash Sale: Midnight Premiere" shows (tomorrow, mostly sold out) in the
   Hyderabad listing, 1,000 `loadtest-*@example.com` users, `demo-*` users from the demo scripts. `make seed reset=1`
   resets the catalog (bookings keep their rows); users stay.
4. **`.env` is missing the new optional vars** (`GRAFANA_ADMIN_PASSWORD`, booking/worker tunables): Compose defaults
   are used. `.env.example` documents all of them.
5. The Helm chart has **never run on a cluster**: kubeconform validates the schema, not behaviour (ingress-nginx regex
   ordering for the blocked internal paths in particular).
6. The SQLAlchemy OTel instrumentation officially supports SQLAlchemy < 2.1; I skip its version gate (a test proves SQL
   spans still appear). Re-check when upgrading either.
7. Postgres image `17.12-alpine3.24` has 1 CRITICAL (in `gosu`) + 32 HIGH: third-party, no patched tag yet.
8. The network change (fixed edge subnet) needed `docker compose down` once; done. If `make up` ever says the network
   "has incorrect config", run `make down` first.

---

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
| 02:00 | Test fix: random ticket code (the test DB keeps rows between runs) | `bc12c7f` | make test green |
| 02:05 | React app: auth (cookie session, CSRF token in memory, `/me` on reload, safe `next` redirect), events + filters + pagination, event detail, show page with SVG seat map (states, category colours, legend, keyboard), hold countdown, checkout with one Idempotency-Key per hold, booking status polling, my bookings, admin forms (lazy-loaded). Bug found while testing: seats were clickable before availability loaded, so a held seat could be "selected" and then silently dropped; the seat map now waits for availability | `4342495` | 15 vitest tests; eslint/prettier/tsc clean; checked in a browser against the stack |
| 02:10 | Image: node build → `nginx-unprivileged` slim (30 MB), read-only, Traefik `PathPrefix(/)` priority 1 | `03c1af5` | `curl /` 200, deep link `/shows/x` 200 (SPA fallback), `/api/*` still routed |
| 02:15 | `make e2e`: Playwright image on the edge network (localhost forwarder so the `Secure` cookie works over HTTP), worker temporarily at decline/error rate 0 | `14d5e91` | e2e passed: signup → seat → hold → pay → CONFIRMED with ticket code → listed in My bookings; worker restored to `PAYMENT_DECLINE_RATE=0.1` |

## Phase 6 — Observability (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 09:30 | Tracing in `libs/common` (OTLP/HTTP → Alloy; FastAPI, SQLAlchemy, Redis, httpx, aio-pika), RED histogram `http_server_request_duration_seconds{method,route,status}` in the shared middleware, outbox `traceparent` → relay PRODUCER span → worker CONSUMER span. `/metrics` added to auth and hello. Found: the SQLAlchemy instrumentation silently skips SQLAlchemy 2.1 (version gate); `skip_dep_check` + a test that SQL spans appear | `863aa4c` | 39 common tests; Tempo shows one 29-span trace for a booking: POST /bookings (Redis, SELECT, catalog GET + its Redis, 3 INSERTs) → `booking.created publish` (relay) → `booking.created process` (worker: SELECT, UPDATE, ticket INSERT) |
| 09:45 | Compose `obs` profile + Alloy (OTLP, Docker-DNS scrape of every replica, Traefik + RabbitMQ per-queue metrics, Docker logs with trace_id as structured metadata), Prometheus rules (SLO recording, burn-rate, latency, payment lag, DLQ, outbox lag, scrape health) with promtool tests, 5 generated dashboards; frontend route no longer swallows `/api/*` (unknown API paths are 404, not the SPA) | `57effda` | `make obs-check` (13 rules, 4 tests pass); every target `up`; `scripts/check_dashboards.py`: 62 queries, 0 errors; Loki returns booking + worker lines for one trace_id; Grafana shows 5 dashboards |
| 09:50 | ADR-0007, `docs/observability.md`, 6 runbooks | `3ecf58b` | review |

## Phase 7 — Hardening & scale proof (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 10:10 | Auth: per-user session index + `POST /sessions/revoke-all` (log out everywhere); Origin allow-list on `/login` and `/signup` | `bcc807b` | 6 new integration tests (two devices both logged out; foreign / `null` Origin → 403; no Origin → allowed) |
| 10:12 | Auth CLI `loadtest-sessions` (local/test only) | `a0d90e7` | test: sessions readable by `SessionReader`; refuses `ENVIRONMENT=prod` |
| 10:25 | Edge: Traefik rate limits (auth per IP 5/s burst 20; holds per session 5/s burst 10), strict CSP + COOP, `/readyz` `/metrics` `/docs` `/redoc` `/openapi.json` not routed publicly (404), docs off outside `ENVIRONMENT=local`, uvicorn trusts `X-Forwarded-For` only from Traefik's fixed IP (edge subnet 10.250.0.0/24). Found while verifying: `crossOriginOpenerPolicy` is not a Traefik field and silently dropped the whole file provider (every route 404) → custom header; the holds router lost to the longer booking rule → explicit priority | `2d0a6e5` | curl: internal paths 404, headers present, evil Origin 403, 40 logins with 40 spoofed `X-Forwarded-For` → one `login_ip` bucket; 30 holds from one session → 429 after the burst, another session unaffected; e2e passes under the CSP |
| 10:40 | Slim images: Alpine builder (musllinux wheels), runtime = trimmed Python copied into `scratch`, stripped `.so` files, no bytecode, `uvicorn` + `uvloop` + `httptools` instead of `uvicorn[standard]`: 336–349 MB → 116–122 MB | `edf6528` | `docker images`; imports smoke test; full suite green on the new images |
| 10:45 | k6 flash sale + `make loadtest` + catalog `--flash-sale` seed | `c364395` | first run below |
| 10:47 | `make scan` (gitleaks, Trivy, ZAP in Docker) | `67fda00` | run below |
| 11:00 | Load test run A: 27 × 500 from DB pool exhaustion (connections held idle-in-transaction across Redis/catalog calls) → `release_connection` before slow I/O; Traefik limit 384 MB | `b67ff6a` | run B: 0 errors |
| 11:05 | k6 fixes: Idempotency-Keys unique per show (reused users made keys collide → correct 409s), users keep trying while seats are only held | `6240177` | run B: 100/100 seats sold |
| 11:20 | Results: 1 replica p95 confirm 3.45 s, 3 replicas 1.81 s (all: 3.9 s → 1.2 s), 0 unexpected responses, **0 seats sold twice (SQL)** in every run | `be7a6fd` | `docs/results/flash-sale.md` |
| 11:30 | Dependency outages answer 503 + Retry-After instead of 500 (prep for drills) | `30a3e07` | 2 new tests (Redis down, Postgres down) |
| 11:32 | `make admin` promotion ends the user's sessions, so the new role applies at next login (security Low item) | `e5ada0e` | test: old session 401 after promotion, next login role=admin |
| 11:40 | Frontend runtime → Alpine + Alpine's nginx 1.30.8 (Trivy: 4 CRITICAL nginx CVEs in nginx-unprivileged's 1.30.6, not fixable with `apk upgrade`) | `f72a33b` | Trivy: frontend 0 CRITICAL / 0 HIGH; non-root (uid 100); e2e passes |
| 11:45 | Failure drills: kill Redis (503s, recovered ~1 s after restart), SIGKILL worker (28 messages redelivered, 97 tickets for 97 confirmed), restart Postgres (~3 s of 503s), stop relay (100 events waited, published 8 s after restart). Bugs fixed on the way: Redis outage was a 500; requests could hang on DNS for a missing dependency → 8 s request deadline (`5530d65`); Postgres restart (SQLSTATE 57P03 wrapped as plain DBAPIError) was a 500 → classified by SQLSTATE (`85ebe42`). Drill tool bug: it bucketed results by request start time | `5530d65`, `85ebe42` | re-drilled after each fix; SQL after each drill: 0 seats sold twice, 0 pending, 0 duplicate tickets, 0 unpublished outbox rows |
| 11:55 | `make scan` final: gitleaks clean (all refs); Trivy 0/0 for all SeatSurge images (third-party findings documented); ZAP 0 FAIL; added COEP + CORP headers | `0ede268` | scan + e2e re-run |
| 12:00 | Docs: `docs/results/{flash-sale,failure-drills,security}.md`, roadmap Phase 7, README, architecture security model, standards commands | `0d7b307` + this commit | make lint test green (212 tests: 197 Python + 15 vitest); auth, catalog, booking demos pass |

## Phase 8 — Kubernetes (stretch) (2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 12:20 | Helm umbrella chart (`apps:` map → Deployment/Service/PDB/HPA per app, migration hook Jobs, Ingress with internal paths blocked, dev data stores, restricted pod security); `make helm-check` | `f65a0c3` | helm lint (production + kind values): 0 failures; kubeconform -strict k8s 1.33: 30/30 and 38/38 valid |
| 12:25 | kind config + `scripts/kind-up.sh` (explicit `--context kind-seatsurge` on every call, because this machine's current context is an EKS cluster) | `f65a0c3` | `bash -n`; **not run: BLOCKED, `kind` not installed** |
| 12:30 | docs/kubernetes.md, roadmap | `85eefc0` | review |
| 12:35 | Final check | this commit | make lint test (212), obs-check, stack healthy |

## Phase 9 — Azure build stage (in progress, 2026-11-29)

| Time (IST) | Step | Commit | Verified by |
|---|---|---|---|
| 12:50 | ADR-0008 (Azure dev environment) and ADR-0009 (Azure DevOps pipelines, federated least-privilege identity, two Terraform roots: `envs/dev` pipeline-managed, `envs/dev-admin` laptop-only) | `2dcb38e` | review |
| 13:00 | Pinned versions (registry/Docker Hub, 2026-11-29): Terraform 1.17.2, azurerm 5.15.0, azuread 3.10.0, azuredevops 1.16.0, random 3.9.1, time 0.14.2, tflint v0.66.0 + azurerm ruleset v0.33.0, Checkov 3.4.11. Checked against the azurerm 5.15 provider schema: Key Vault `rbac_authorization_enabled`; Postgres `administrator_password_wo` and Key Vault secret `value_wo` (write-only, so secrets stay out of state); `ephemeral "azurerm_key_vault_secret"` exists (Postgres can read the admin password back from Key Vault); Flux kustomizations support `post_build.substitute`; AKS `workload_autoscaler_profile.keda_enabled`, `key_vault_secrets_provider`, `network_data_plane`; provider needs `subscription_id`, `resource_provider_registrations` | — | `terraform providers schema -json` |

**Next (not started):** Terraform (bootstrap, modules network/acr/keyvault/postgres/aks/identity/flux/budget/azdo, roots, `terraform test` with mock providers, `make tf-check`) → Helm chart Azure mode (Workload Identity, SecretProviderClass, Redis ACL users, NetworkPolicies, KEDA, Traefik IngressRoutes, DB bootstrap Job with `worker_svc`) → `deploy/gitops/` (Flux) → `.azure-pipelines/` + offline checks → `make azure-stop/start/destroy` → docs (azure.md, gitops.md, deploy-day.md), roadmap, README, summary at the top of this log.
