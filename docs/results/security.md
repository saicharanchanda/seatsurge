# Security scan results

`make scan` ([`scripts/scan.sh`](../../scripts/scan.sh)) runs three scanners from pinned Docker images,
nothing installed locally. Reports go to `scan-results/` (git-ignored). Static checks (ruff's `S` rules,
the bandit set) run in `make lint`.

Last run: 2026-11-29, against the stack built from `main` at that time.

## Summary

| Scanner | Scope | Result |
|---|---|---|
| gitleaks v8.30.1 | entire git history (all refs) | **No leaks** |
| Trivy 0.76.2 | all 15 images the stack runs (HIGH + CRITICAL, fixable only) | **SeatSurge images: 0 CRITICAL, 0 HIGH.** Third-party: see below |
| ZAP baseline 2.17.0 | passive scan of http://traefik:8080 (SPA + API through the proxy) | **0 FAIL**, 3 informational WARN after fixes |
| ruff `S` (bandit rules) | all Python | clean (`make lint`) |

## Trivy

| Image | CRITICAL | HIGH | Notes |
|---|---|---|---|
| seatsurge/auth, booking, catalog, worker, hello | 0 | 0 | Alpine + trimmed Python in `scratch` |
| seatsurge/frontend | 0 | 0 | **Fixed**: the first scan found 4 CRITICAL + 5 HIGH in the `nginx-unprivileged` base (nginx 1.30.6 from nginx.org's repo, musl, zlib). `apk upgrade` couldn't fix nginx, so the runtime is now Alpine 3.24.4 + Alpine's patched nginx 1.30.8, still non-root |
| postgres:17.12-alpine3.24 | 1 | 32 | CRITICAL is in the Go stdlib of `gosu` (CVE-2025-68121), HIGHs in `gosu`'s Go stdlib and `libxml2`. No newer 17.x Alpine tag at scan time. **Risk:** `gosu` runs only at container start to drop root; Postgres is bound to 127.0.0.1 and reachable only from the backend network. **Action:** bump the tag when 17.13 ships; on Azure this becomes Flexible Server |
| grafana/grafana:13.3.2 | 0 | 15 | obs profile only, 127.0.0.1; bump with the next Grafana patch |
| grafana/tempo:2.10.10 | 0 | 2 | obs profile only |
| prom/prometheus:v3.16.0 | 0 | 2 | obs profile only |
| redis:7.4.12-alpine3.22 | 0 | 2 | backend network only; bump tag when available |
| traefik, rabbitmq, alloy, loki | 0 | 0 | |

The script fails only on CRITICAL in **our** images: third-party findings are fixed by bumping tags, which
is a decision rather than a code change.

## ZAP baseline

First run: 0 FAIL, 4 WARN. Fixed the two that were real:

| Finding | Risk | Action |
|---|---|---|
| Cross-Origin-Embedder-Policy missing | Low | **Fixed**: `require-corp` at Traefik (the app loads nothing cross-origin) |
| Cross-Origin-Resource-Policy missing | Low | **Fixed**: `same-origin` at Traefik |
| Information Disclosure – Suspicious Comments | Info | A word like "TODO"/"user" inside the minified React bundle (library code). Accepted |
| Storable and Cacheable Content | Info | Hashed `/assets/*` are cached for a year on purpose; `index.html` is `no-cache` |
| Modern Web Application | Info | It is a SPA, so ZAP's spider can't crawl client-side routes. Accepted; the API is covered by the integration tests |

All the header checks pass: CSP (`default-src 'self'; script-src 'self'; style-src 'self'; …;
frame-ancestors 'none'`), X-Frame-Options, X-Content-Type-Options, Referrer-Policy, Permissions-Policy,
cookie flags (HttpOnly, Secure, SameSite), no server banner, no anti-CSRF gaps.

## Other hardening done in Phase 7

- Edge rate limits: `/api/auth/*` 5 req/s per client IP (burst 20); `/api/booking/holds` 5 req/s per
  session (burst 10), on top of auth's own per-IP/per-account limits and lockout.
- Internal endpoints are not routed publicly: `/readyz`, `/metrics`, `/docs`, `/redoc`, `/openapi.json`
  → 404 through Traefik; API docs are also disabled in the app outside `ENVIRONMENT=local`.
- Trusted proxy: uvicorn trusts `X-Forwarded-For` only from Traefik's fixed address. Verified: 40 logins
  with 40 different spoofed `X-Forwarded-For` values all count against one IP bucket.
- Origin allow-list on `/login` and `/signup`; "log out everywhere"; promotion to admin ends old sessions.
- Dependency outages answer 503 + `Retry-After` (never 500 with a stack trace); 8 s request deadline.

## Open (documented, not done)

- Per-service Redis ACL users (ADR-0003 safeguard 4) and a dedicated `worker_svc` DB role (ADR-0006):
  both need new secrets in `.env`, which this unattended run did not edit.
- Lockout and password reset (not built yet) should revoke all sessions with the new index.
- TLS: everything is plain HTTP on 127.0.0.1 locally; HSTS is configured and starts working with TLS on AKS.
