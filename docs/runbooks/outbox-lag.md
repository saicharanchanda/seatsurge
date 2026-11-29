# Runbook: OutboxLagHigh

**Alert:** the oldest unpublished row in `booking.outbox` is more than 60 s old (`outbox_lag_seconds`).

## Impact
Bookings are created (customers see "Processing your payment…") but their `booking.created` events don't
reach RabbitMQ, so no payment happens. Nothing is lost: the rows wait in Postgres and are published as soon
as the relay works again.

## Check
1. Is `booking-relay` running? `make ps`, `make logs s=booking-relay`.
2. `curl` its readiness from inside the network: `docker compose ... exec booking-relay python -c
   "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/readyz').read())"`:
   Postgres and RabbitMQ OK?
3. Logs: `{service="booking-relay"} | json | message="relay_batch_failed"`: the `detail` field has the error
   (broker unreachable, unroutable message, DB error).
4. SQL: `SELECT count(*), min(created_at) FROM booking.outbox WHERE published_at IS NULL;`

## Fixes
- RabbitMQ down: restart it; the relay reconnects (robust connection) and catches up.
- Relay crashed or stuck: `docker compose ... restart booking-relay`. Safe at any time: rows are only
  marked published after the broker confirmed them.
- Backlog after an outage: run more relays, `--scale booking-relay=2` (`FOR UPDATE SKIP LOCKED` gives each
  relay different rows).
