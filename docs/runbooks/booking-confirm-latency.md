# Runbook: BookingConfirmLatencyHigh

**SLO:** p95 of `POST /api/booking/bookings` < 500 ms. Alert after 10 minutes above it.

## What users see
"Booking…" spins for a second or more after pressing Pay. Holds may expire if it gets much worse.

## Check
1. Grafana → **SeatSurge · Flash sale (live)**: is this a traffic spike (holds/s, bookings/s)? How many
   booking replicas are up?
2. Grafana → Explore → Tempo: search `service.name=booking` with `duration > 500ms`. In the slow traces,
   which child span is long?
   - `GET /shows/{id}` (httpx → catalog): the confirmation reads the show fresh from catalog.
   - `INSERT` / `COMMIT`: Postgres is slow (locks, I/O, or contention on `booking_seats`).
   - Redis spans: Redis is saturated.
3. Grafana → **Service RED** for `catalog`: is catalog itself slow?

## Fixes
- Traffic spike, CPU-bound: `docker compose ... up -d --scale booking=3` (stateless; Traefik balances).
- DB pool waits: raise `BOOKING_DB_POOL_SIZE` (per replica) within Postgres `max_connections`.
- Catalog slow: check its cache hit ratio (`cache_hits_total` vs `cache_misses_total`); scale catalog.
- Postgres slow: check `pg_stat_activity` for long transactions or lock waits.
