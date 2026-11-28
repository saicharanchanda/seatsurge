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
cp .env.example .env
make up        # app at http://localhost:8080
make up-obs    # + Grafana at http://localhost:3000
```

Host ports: Traefik `8080` (dashboard `8081`), Postgres `5433`, Redis `6380`, RabbitMQ UI `15672`, all bound to
`127.0.0.1`. Postgres and Redis use non-default ports so SeatSurge can run alongside other local projects.
