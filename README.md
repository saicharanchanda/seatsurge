# SeatSurge 🎟️

A production-style ticket-booking platform built to demonstrate platform engineering end to end:
login and sessions, caching, contention-safe seat booking, async workers, security hardening,
full observability (metrics, logs, traces, SLOs) and horizontal scaling. Built locally with Docker Compose,
deployed to Azure AKS.

> Status: 🚧 in development. See [docs/roadmap.md](docs/roadmap.md).

## Highlights (to be proven with results)
- No double bookings under a 1,000-user flash sale (Redis seat locks + Postgres unique constraint)
- Server-side sessions, CSRF protection, rate-limited login with lockout
- One trace from click → booking → queue → worker, in Grafana Tempo
- SLO burn-rate alerting with runbooks

## Docs
- [Architecture](docs/architecture.md)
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

Host ports: Traefik `8080` (dashboard `8081`), Postgres `5433`, Redis `6380`, RabbitMQ UI `15672`, all bound to
`127.0.0.1`. Postgres and Redis use non-default ports so SeatSurge can run alongside other local projects.
