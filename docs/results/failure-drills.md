# Failure drills

**Question:** what happens to users and to data when a dependency fails mid-traffic, and does the system
recover by itself?

**Answer:** in all four drills no seat was sold twice, no booking was lost or stuck, and the system
recovered without manual steps. The drills found three real bugs (500s instead of 503s, and a request that
could hang on a missing dependency); all three are fixed and re-drilled below.

## How the drills were run

- Stack: `make up` (core profile) on the local laptop (Docker Desktop, 12 CPUs, 4 GB).
- Traffic: [`scripts/lib/drill_traffic.py`](../../scripts/lib/drill_traffic.py), a few users looping
  availability → hold → confirm on a fresh 100-seat show (`python -m app.seed --flash-sale`), printing the
  HTTP status codes per second. Payments use the default simulator (10 % declined, 5 % transient errors).
- Faults: `docker kill` (SIGKILL, no graceful shutdown), `docker stop`, `docker restart`.
- Checks afterwards, in SQL: no `(show_id, seat_id)` sold twice, no booking left `PENDING_PAYMENT`, no
  booking with two tickets, no unpublished outbox rows.

## Summary

| Drill | What users saw | Data afterwards | Recovery | Bugs found → fixed |
|---|---|---|---|---|
| 1. Kill Redis for 20 s | Every request that needs Redis (sessions, holds, availability) got **503 + Retry-After**; catalog browsing kept working from Postgres (cache errors fall back) | 0 seats sold twice; 0 pending; holds made before the kill survived (AOF) and expired normally | ~1 s after Redis was back | A Redis outage was a **500** → mapped to 503 (`30a3e07`); requests could take ~4 s each because Docker DNS forwards the missing `redis` name to the host resolver → 8 s request deadline (`5530d65`) |
| 2. SIGKILL the worker mid-processing, 13 s down | Nothing: bookings stayed "Processing payment…" a little longer | 28 unacked messages went back to the queue; after restart all 29 pending bookings were processed; 97 CONFIRMED with exactly 97 tickets, 0 duplicates | All pending processed within seconds of restart | none |
| 3. Restart Postgres (~3 s) | **503**s for ~3 s, then normal | 0 seats sold twice, 0 pending, outbox fully published; the relay logged one failed batch and backed off; the worker retried 11 messages via the 1 s retry queue | ~3 s | A Postgres restart surfaced as a **500** ("the database system is shutting down" is a plain `DBAPIError`) → classify by SQLSTATE (`85ebe42`) |
| 4. Stop the outbox relay for 15 s | Nothing at checkout: bookings were created (100 in 10 s) and showed "Processing payment…" | 100 outbox rows waited unpublished (oldest 12 s); none lost | Backlog published 8 s after the relay restarted; all payments done 6 s later (88 CONFIRMED, 12 FAILED) | none |


## Drill 1: kill Redis

```
t=  7s  avail:200=7  confirm:201=6  confirm:503=1  hold:201=7     ← docker kill redis
t=  8s  avail:503=1
t= 12s  avail:503=2                                                ← ~4 s per request: DNS lookup of "redis"
t= 16s  avail:503=1                                                   fails slowly once the container is gone
 …
t= 26s  avail:503=1                                                ← docker start redis
t= 29s  avail:200=5  confirm:201=2  hold:201=3  hold:409=2         ← recovered
```
- No 500s after the fix. Booking, auth and catalog answer `/healthz` (liveness) throughout, so Docker
  doesn't restart them, while `/readyz` reports `redis: error`, so a load balancer stops sending them traffic.
- `hold:409` after recovery: a user whose confirmation got a 503 still owned a hold (Redis persisted it
  with AOF) and was told `hold_exists`. The frontend handles this by taking them back to that hold's
  checkout; the hold expires after 5 minutes otherwise.
- First run, before the fix: requests seemed to stop completing for ~20 s. That was partly a bug in the
  drill tool (it reported results under the second the request *started*), and partly real: each request
  waited ~4 s on DNS. The 8 s request deadline now bounds any hung dependency (test:
  `test_request_deadline_turns_a_hang_into_503`).

## Drill 2: SIGKILL the worker

- `rabbitmqctl list_queues` right after the kill: `worker.booking-created  28 messages, 0 unacked`. The
  messages the worker had prefetched but not acked went back to the queue because the channel died.
- Restarted after 13 s: all 29 pending bookings processed; `SELECT booking_id FROM booking.tickets GROUP
  BY booking_id HAVING count(*) > 1` is empty. Redeliveries of messages that had already been processed
  are no-ops because the worker only acts on bookings still `PENDING_PAYMENT` (ADR-0006).
- Not covered here: a payment that succeeded at the "gateway" just before the kill would be charged
  again on redelivery. The simulator receives the booking id as an idempotency key; a real gateway would
  deduplicate on it.

## Drill 3: restart Postgres

```
t=  4s  avail:200=12  confirm:201=12  hold:201=12   ← docker restart postgres
t=  5s  avail:200=3   avail:503=3     confirm:201=3
t=  8s  avail:200=6   confirm:201=6   hold:201=6     ← recovered (pool_pre_ping replaces dead connections)
```
- `booking-relay`: one `relay_batch_failed`, then it backed off 2 s and continued; nothing published twice
  or lost (`unpublished outbox = 0`).
- `worker`: 11 `message_retried` (DB unavailable → 1 s retry queue), then all processed.
- Before the fix one request returned 500: SQLAlchemy reports `CannotConnectNowError` as a generic
  `DBAPIError`. The error handler now treats SQLSTATE class 08 and 57P01–57P03 as an outage (503) and
  everything else as a bug (500) (`test_database_errors_are_classified`).

## Drill 4: stop the relay

The transactional outbox did its job: bookings and their events are committed together, so with the relay
down nothing is lost, only delayed. The `OutboxLagHigh` alert (oldest unpublished row > 60 s for 2 min)
would page if this lasted; see [runbooks/outbox-lag.md](../runbooks/outbox-lag.md). Had it lasted more than
15 minutes, the sweeper would have expired those bookings and freed their seats, and the late
`booking.created` messages would have been ignored because the bookings were no longer pending.

## Not drilled (next time)

- Slow Postgres (latency injection, e.g. `tc netem` in a sidecar) rather than down: the pool timeout
  (5 s) and the 8 s request deadline should bound it; not measured.
- RabbitMQ down: the relay keeps rows unpublished and reconnects (robust connection); the worker
  reconnects. Expected to behave like drill 4; not run.
- Network partition between booking and catalog: holds and confirmations would answer 503
  `catalog_unavailable`, covered by unit tests only.
