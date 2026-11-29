# SeatSurge 🎟️

A production-style ticket-booking platform built to demonstrate platform engineering end to end:
login and sessions, caching, contention-safe seat booking, async workers, security hardening,
full observability (metrics, logs, traces, SLOs) and horizontal scaling. Built locally with Docker Compose,
deployed to Azure AKS.

> Status: Phases 0–7 done locally (auth, catalog, booking, worker, frontend, observability, hardening). Next: Kubernetes, then Azure. See [docs/roadmap.md](docs/roadmap.md).

## Highlights (with results)
- **No double bookings under a 1,000-user flash sale**: Redis seat locks (one Lua script, all-or-nothing) +
  a Postgres unique constraint; proven with SQL after every run ([flash-sale results](docs/results/flash-sale.md))
- **Safe through failures**: transactional outbox, idempotent confirmation, TTL retry queues + DLQ; Redis,
  Postgres, worker and relay failures drilled, with 3 bugs found and fixed ([failure drills](docs/results/failure-drills.md))
- **Security**: server-side sessions, CSRF, Origin checks, rate limits, lockout, strict CSP, non-root
  read-only containers of about 120 MB; gitleaks/Trivy/ZAP clean ([security results](docs/results/security.md))
- **One trace from click → booking → queue → worker** in Grafana Tempo, logs linked by `trace_id`, SLO
  burn-rate alerts with runbooks ([observability](docs/observability.md))

## Docs
- [Development log + morning report](docs/dev-log.md)
- [Architecture](docs/architecture.md)
- [Observability](docs/observability.md) · [Runbooks](docs/runbooks/)
- Results: [flash sale](docs/results/flash-sale.md) · [failure drills](docs/results/failure-drills.md) · [security](docs/results/security.md)
- [Roadmap](docs/roadmap.md)
- [Decisions (ADRs)](docs/adr/)
- [Engineering standards](docs/engineering-standards.md)

## Quick start (local)
```bash
cp .env.example .env     # then change every CHANGE_ME
make up                  # build + start the stack, run migrations: app at http://localhost:8080
make seed                # Hyderabad venues, events and two weeks of shows
make admin email=you@example.com   # optional: an admin account for /admin
make frontend-deps       # once: npm ci for the frontend tooling
make lint test           # everything green?
make e2e                 # browser test: sign up → pick a seat → pay → CONFIRMED
```

Demos (each runs against the live stack through Traefik and prints what it proves):
`scripts/auth-demo.sh`, `scripts/catalog-demo.sh`, `scripts/booking-demo.sh`.

More:
```bash
make up-obs              # + Alloy, Prometheus, Loki, Tempo, Grafana (http://localhost:3000), tracing on
make loadtest            # k6 flash sale: 1,000 users, 100 seats, then the SQL proof (replicas=3 to scale)
make scan                # gitleaks, Trivy, ZAP baseline (Docker images, nothing to install)
```

Host ports, all bound to `127.0.0.1`: Traefik `8080` (dashboard `8081`), Postgres `5433`, Redis `6380`,
RabbitMQ AMQP `5673` and UI `15672`; with `make up-obs`, Grafana `3000`, Prometheus `9090`, Alloy `12345`.
Postgres, Redis and RabbitMQ use non-default ports so SeatSurge can run alongside other local projects.
