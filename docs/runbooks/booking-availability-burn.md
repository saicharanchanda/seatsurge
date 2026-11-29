# Runbook: BookingAvailabilityFastBurn / BookingAvailabilitySlowBurn

**SLO:** 99.5 % of `POST /api/booking/bookings` return a non-5xx response (30-day window).
**Fast burn (page):** error ratio > 7.2 % over both 1 h and 5 min (14.4× budget burn).
**Slow burn (ticket):** error ratio > 3 % over both 6 h and 30 min (6× budget burn).
4xx responses (seat taken, hold expired, validation) are not errors: they're correct answers.

## What users see
"Something went wrong" at checkout. Seats stay held until the hold expires, so they can retry.

## Check
1. Grafana → **SeatSurge · Service RED**, service `booking`: which status codes, since when?
2. Grafana → Explore → Loki: `{service="booking"} | json | level="ERROR"`. Open a line's `trace_id`
   ("View trace") to see which span failed: Postgres, Redis or the catalog call.
3. `curl -s localhost:8080/api/booking/readyz`: Postgres and Redis reachable?
4. `docker compose ... ps` (or `make ps`): is a booking replica restarting (OOM, crash loop)?

## Likely causes and fixes
| Signal | Cause | Fix |
|---|---|---|
| `catalog_unavailable` 503 in logs | catalog down or slow; confirmation reads the show fresh | `make logs s=catalog`; restart catalog; check Postgres |
| Redis errors / timeouts | Redis down or saturated | `make logs s=redis`; restart redis (holds are lost: users re-hold) |
| `QueuePool limit` / pool timeout | DB pool exhausted under load | scale booking (`--scale booking=3`) or raise `BOOKING_DB_POOL_SIZE` (watch Postgres `max_connections`) |
| Postgres errors | Postgres restarting or out of connections | `make logs s=postgres`; see `failure-drills.md` |

## Afterwards
Note the time window and cause in the incident log. If budget was spent, slow risky changes until it recovers.
