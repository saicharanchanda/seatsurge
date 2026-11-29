# Runbook: PaymentLagHigh

**SLO:** p95 time from booking creation to its final status (CONFIRMED / FAILED) < 30 s.
Metric: `booking_payment_lag_seconds` (observed by the worker when it records the outcome).

## What users see
"Processing your payment…" for a long time after checkout.

## Check, in pipeline order
1. **Outbox**: Grafana → **Queue & worker** → *Outbox*. Lag rising? Then the relay isn't publishing:
   see [outbox-lag.md](outbox-lag.md).
2. **Queue**: *Messages by queue*. `worker.booking-created` growing means the workers can't keep up.
   Messages piling up in `…retry.*` means payments are failing transiently (gateway errors).
3. **Worker**: *Messages / s by outcome* and *Payment call duration p95*. Payment latency up? Lots of `retried`?
4. Logs: `{service="worker"} | json | level=~"WARNING|ERROR"`.

## Fixes
- Workers saturated: `docker compose ... up -d --scale worker=3` (competing consumers on one queue), or
  raise `WORKER_PREFETCH` (messages processed concurrently per replica).
- Gateway errors (simulated: `PAYMENT_ERROR_RATE`): retries add 1 s, 5 s, 25 s delays. Fix the dependency;
  messages that exhaust retries go to the DLQ (see [dead-letter-queue.md](dead-letter-queue.md)).
- Worker down: see [service-down.md](service-down.md). Unacked messages return to the queue, so nothing is lost.
