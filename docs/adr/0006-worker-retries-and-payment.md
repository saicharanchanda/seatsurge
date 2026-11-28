# ADR-0006: Worker: retries, dead-lettering, idempotency and its database access

- Status: Accepted — pending review by Charan
- Date: 2026-11-29

## Context
The worker consumes `booking.created` (published at least once by the outbox relay, ADR-0005), simulates
payment, then confirms the booking and issues a ticket, or fails it and frees its seats. Pending bookings
that are never paid must expire. Messages can be duplicated, malformed, or hit transient errors.

## Decisions

### 1. Retries with TTL queues and a dead-letter queue
Topology (declared by `libs/common/messaging.py`, shared with the relay):
- `worker.booking-created` (durable, bound to `booking.created`), manual ack, prefetch `WORKER_PREFETCH`.
- Transient error (payment gateway error, DB/Redis blip, any unexpected exception): the worker publishes a
  copy to `worker.booking-created.retry.<delay>ms` (delays 1 s, 5 s, 25 s, 25 s, …) with `x-attempt` + 1,
  then acks the original. The retry queue has `x-message-ttl` and dead-letters back to the main queue.
  Retries don't block the queue (unlike `nack(requeue=True)`), and the delay grows per attempt.
- After `WORKER_MAX_ATTEMPTS` attempts the message goes to `worker.booking-created.dlq` with the last
  error in a header. A poison message (not JSON, missing fields, unknown booking) is rejected without
  requeue and dead-lettered by the main queue's DLX straight away: retrying can't fix it.
- A booking whose message ended in the DLQ stays `PENDING_PAYMENT` until the expiry sweeper expires it, so
  its seats are freed either way.

### 2. Idempotency: the booking's status is the guard
Each message is handled as: read the booking; if it isn't `PENDING_PAYMENT`, ack and do nothing (a
duplicate or a late retry). Otherwise call the payment simulator **outside** any transaction (never hold a
row lock across a network call), then in one transaction `SELECT … FOR UPDATE` the booking again and apply
the result only if it is still `PENDING_PAYMENT`. Two replicas handling the same duplicate both "charge",
but only one result is recorded; a real gateway would deduplicate the charge with the booking id as its
idempotency key, which the simulator also takes.

### 3. Payment simulator
`PAYMENT_LATENCY_MS_MIN/MAX` (uniform), `PAYMENT_DECLINE_RATE` (final: booking → `FAILED`, seats freed) and
`PAYMENT_ERROR_RATE` (transient gateway error: retried). Declines and errors are different on purpose: a
declined card must not be retried; a timeout should be.

### 4. Confirm / fail / expire
- Success: status `CONFIRMED` + a `booking.tickets` row (unique 10-character code, QR payload string).
- Decline: status `FAILED` and the booking's `booking_seats` rows deleted in the same transaction, so the
  seats can be sold again. The availability cache for the show is invalidated (Redis db2).
- Sweeper (in the worker process, every `SWEEP_INTERVAL_S`): `PENDING_PAYMENT` older than
  `PENDING_PAYMENT_TIMEOUT_S` → `EXPIRED`, seats deleted. Claims rows with `FOR UPDATE SKIP LOCKED`, so
  several worker replicas can sweep at once.

### 5. Database access: the worker is part of the booking context
The worker reads and writes `booking.*` and connects as `booking_svc`. It is a separate service so it can
scale on queue depth (KEDA later), but it owns no schema of its own; the tickets table belongs to the
booking schema and its migration lives in `services/booking`. The worker declares the columns it uses as
SQLAlchemy Core tables, and an integration test checks them against the migrated database, so drift fails a
test instead of production.

**Follow-up for review:** a dedicated `worker_svc` role with only `SELECT/UPDATE` on `bookings`,
`SELECT/DELETE` on `booking_seats` and `INSERT` on `tickets` would be tighter. It needs a new
`WORKER_DB_PASSWORD` in `.env`, which this unattended run must not edit, so it is deferred.

### 6. Graceful shutdown
On SIGTERM the worker cancels its consumer (no new deliveries), waits up to `WORKER_DRAIN_TIMEOUT_S` for
in-flight messages to finish and be acked, then closes the channel. Prefetched but unstarted messages are
unacked, so RabbitMQ redelivers them to another replica.

## Consequences
- Delivery to the side effect (payment) is at-least-once; the recorded outcome is exactly-once.
- The DLQ needs an alert (Phase 6) and a way to replay (documented in the runbook).
- Worker and booking share a schema contract, guarded by a test.
