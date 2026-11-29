# Flash-sale load test

**Question:** when 1,000 logged-in users try to buy the same 100 seats within 10 seconds, does SeatSurge
stay up, stay correct (no seat sold twice), and how fast is it?

**Answer (local laptop):** correct in every run, with 0 seats sold twice, proven with SQL; no unexpected
errors after one fix; all 100 seats sold. Latency is CPU-bound on the laptop: p95 confirmation 3.5 s with
one booking replica, **1.8 s with three** (p95 over all requests 3.9 s → 1.2 s). The 500 ms SLO is not met
on this machine (see "Why it's slow here").

## Setup

| | |
|---|---|
| Machine | Windows 11 laptop, Docker Desktop VM with 12 CPUs and 4 GB RAM; k6 runs in the same VM |
| Stack | `make up` (core profile, tracing off), images as built on 2026-11-29 |
| Scenario | [`loadtest/k6/flash-sale.js`](../../loadtest/k6/flash-sale.js), run by `make loadtest` ([`scripts/loadtest.sh`](../../scripts/loadtest.sh)) |
| Show | fresh "SeatSurge Flash Arena" show per run: 100 seats (50 GOLD ₹999, 50 SILVER ₹499) |
| Users | 1,000 accounts with one session each (`python -m app.cli loadtest-sessions`, local/test only) |
| Load | `ramping-vus`: 0 → 1,000 users in 10 s, then 20 s more. Each user loops: read availability → pick 1–2 free seats at random (70 % one seat) → `POST /holds` → if won, `POST /bookings` with an Idempotency-Key. A user stops after booking, or when every seat is sold |
| Payment | worker defaults: 200–800 ms latency, 10 % declined (seats go back on sale), 5 % transient errors (retried) |
| Expected answers | 409 (someone else was faster) and 429 (rate limited) count as correct responses, not failures |

## Results

| Run | Booking replicas | Requests | req/s | Unexpected responses | p95 all | p95 hold | p95 confirm | p99 confirm | Holds won / lost | Bookings | Seats sold | Seats sold twice |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A (before the fix below) | 1 | 4,353 | 137 | **0.62 %** (27 × 500) | 7.46 s | 3.97 s | 5.26 s | 6.83 s | 94 / 1,567 | 93 | 96 of 100 | **0** |
| B | 1 | 4,060 | 130 | 0 % | 3.93 s | 3.46 s | 3.45 s | 4.92 s | 100 / 1,193 | 100 (89 confirmed, 11 declined) | 100 of 100 | **0** |
| C | 3 | 3,565 | 114 | 0 % | **1.22 s** | **1.44 s** | **1.81 s** | 2.05 s | 92 / 900 | 92 (82 confirmed, 10 declined) | 100 of 100 | **0** |

Raw k6 summaries: [`loadtest/results/`](../../loadtest/results/). Seats from declined payments return to
sale and are bought again, which is why "seats booked" in the JSON (e.g. 115 in run B) exceeds 100 while the
final count is exactly 100.

### The SQL proof (run C; runs A and B gave the same empty first result)

```sql
-- seats with more than one row (must be empty):
SELECT seat_id, count(*) FROM booking.booking_seats WHERE show_id = :'show'
 GROUP BY seat_id HAVING count(*) > 1;
--  (0 rows)

SELECT count(*) AS seat_rows, count(DISTINCT seat_id) AS distinct_seats, 100 AS capacity
  FROM booking.booking_seats WHERE show_id = :'show';
--  seat_rows | distinct_seats | capacity
--        100 |            100 |      100

SELECT status, count(*) FROM booking.bookings WHERE show_id = :'show' GROUP BY status;
--  CONFIRMED | 82
--  FAILED    | 10      (declined payments: their seats were released and resold)
```

`UNIQUE (show_id, seat_id)` on `booking_seats` makes a double sale impossible even if Redis failed open;
the concurrency tests in `services/booking/tests/integration/test_concurrency.py` exercise exactly that
(50 parallel confirmations with Redis bypassed).

## What the runs found

1. **Run A: DB pool exhaustion → 27 × HTTP 500.** Requests took a pooled connection for their first
   query and kept it, idle in transaction, until the response was sent, including while waiting for
   Redis and for the catalog HTTP call during confirmation. At ~140 req/s the pool (10 + 5 overflow)
   ran out and waiters hit the 5 s pool timeout. **Fix** (`release_connection` in
   `services/booking/app/services/bookings.py`): read-only transactions end before slow I/O, and the confirm
   transaction takes a connection only for the writes. Run B: 0 errors at the same load.
2. **Load-test bug: reused Idempotency-Keys.** The first version of the script built keys from the run label,
   VU and iteration; the load-test users are reused across runs, so a second run reused keys with different
   bodies and the API correctly answered `409 idempotency_key_reused`. Keys now include the show id.
3. **Users gave up too early.** Users treated "every seat is held" as sold out and stopped, leaving 42 seats
   unsold when holds failed. They now stop only when every seat is *booked*, and otherwise retry like a real
   fan waiting for holds to expire.
4. **Traefik memory.** At 1,000 connections Traefik reached 234 MB of its 256 MB limit; it's now 384 MB.

## Why it's slow here, and what would make it faster

During the runs every booking replica sat at ~100 % of one CPU and Traefik at 75–90 %, all inside one
Docker VM that also runs k6, Postgres and the rest. Throughput didn't rise with three replicas (≈ 115–135
req/s) because the scenario is a closed loop and ends when the seats are sold. What three replicas changed is
how long each request waits: p95 dropped by about 3×.

Next steps, in order of expected effect (not done in this run):
1. **Profile the booking process** (`py-spy` in a debug image) under load: ~40 req/s per fully busy process
   is low for this amount of work, so something per-request is expensive (candidates: per-request JSON
   access logging, Pydantic validation of the 100-seat show on every confirmation, session JSON parsing).
2. **Serve availability without Python**: it's read by every user on every loop. Caching it at the edge
   for 1 s (or pushing changes over SSE) would remove most booking requests.
3. **More replicas on real hardware**: booking is stateless, so on AKS an HPA on CPU scales it out; k6 should
   run from another machine, not from inside the system under test.

## Reproduce

```bash
make up && make seed
make loadtest              # run B
make loadtest replicas=3   # run C (scales booking to 3, keeps it there: `docker compose ... --scale booking=1` to undo)
```
Watch it live with `make up-obs` → Grafana → *SeatSurge · Flash sale (live)* (leave tracing sampling low,
e.g. `OTEL_SAMPLE_RATIO=0.05`, under load).
