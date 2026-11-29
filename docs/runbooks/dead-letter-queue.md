# Runbook: DeadLetterQueueNotEmpty

**Alert:** `worker.booking-created.dlq` has had messages for 1 minute.

A message lands in the DLQ when the worker gave up after `WORKER_MAX_ATTEMPTS` (header `x-last-error` says
why), or straight away when it is poison (not JSON, missing fields, unknown booking).

## Impact
Those bookings stay `PENDING_PAYMENT`. The expiry sweeper turns them `EXPIRED` after
`PENDING_PAYMENT_TIMEOUT_S` (15 min) and frees their seats, so no seat is stuck forever. But those
customers didn't get a ticket.

## Check
1. RabbitMQ UI http://localhost:15672 → Queues → `worker.booking-created.dlq` → *Get messages*
   (Ack mode: "Nack message requeue true" to only peek). Read `x-last-error` and `x-attempt`.
2. Logs: `{service="worker"} | json | message=~"message_dead_lettered|poison_message"`, then follow the
   `trace_id` to the booking's whole trace.

## Fix, then replay
1. Fix the cause (dependency outage, bug, bad data).
2. If the bookings are still `PENDING_PAYMENT`, move the messages back to the main queue. In the RabbitMQ UI:
   Admin → Shovel Management needs the shovel plugin; without it, use *Move messages* on the queue page
   (`rabbitmq_shovel_management`), or re-publish by hand from *Get messages*.
   Replaying is safe: the worker only acts on bookings that are still `PENDING_PAYMENT`.
3. Poison messages can't be fixed by replaying: record them and purge.
