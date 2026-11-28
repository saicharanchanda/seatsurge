# ADR-0005: Seat holds, booking confirmation and the outbox

- Status: Accepted — pending review by Charan
- Date: 2026-11-29

## Context
Booking is the critical path. During a flash sale thousands of users try to grab the same seats at
once. The rules in `docs/engineering-standards.md` are fixed: Redis `NX` + TTL is the fast path, a
Postgres unique constraint on `(show_id, seat_id)` is the final guarantee, confirmation is idempotent,
and money is integer paise. Several smaller choices were still open.

## Decisions

### 1. Holds: one Lua script, all-or-nothing (Redis db2)
A hold for N seats runs one Lua script that:
1. refuses if the user already has an active hold for this show (`userhold:<show>:<user>`),
2. checks every seat key `seat:<show>:<seat>`, and returns the taken ones without writing anything if any is held,
3. otherwise sets every seat key to the `hold_id` with `PX <ttl>`, records the hold
   (`hold:<hold_id>`, JSON: user, show, seats, expiry), the per-user key, and adds the seats to a
   per-show sorted set `held:<show>` (score = expiry ms) used by the availability endpoint.

Redis runs a script atomically, so two overlapping holds can never both partially succeed, and no
compensating "release the ones I took" step is needed (the naive per-seat `SET NX` loop needs one,
and leaks locks if the process dies half-way). Release is a second script that deletes a seat key only
if its value is still this `hold_id` (compare-and-delete), so a late release can never free someone
else's hold. Limits: at most 10 seats per hold, one active hold per user per show, TTL 5 min (`HOLD_TTL_S`).

After the locks are taken, booking checks Postgres for seats already sold and releases the hold with
`409 seats_unavailable` if any are. Checking *after* locking (not before) closes the window where a
seat is confirmed and its lock released between the check and the lock.

Keys are not hash-tagged for Redis Cluster: one Redis node locally and on AKS for now. Moving to
Cluster needs `{show_id}` hash tags in every key and the hold id to carry the show id.

### 2. Booking reads the show from catalog over HTTP (internal URL)
Booking needs the show's status, start time, venue seat ids and prices. It calls catalog's existing
`GET /shows/{id}` on the internal network (`CATALOG_URL=http://catalog:8000`), which is already
cache-aside in Redis. Holds use a per-process cache of a few seconds (`CATALOG_SHOW_CACHE_S`) so a flash
sale on one show costs catalog almost nothing; confirmation always fetches fresh, so the price snapshot is
current. The alternative, reading `catalog.*` tables directly, would break the schema-per-service rule
(ADR-0002). Catalog being down makes new holds and confirmations fail with 503; existing bookings and
availability keep working.

### 3. Idempotency: per user, stored on the booking row
`POST /bookings` requires `Idempotency-Key` (8–128 chars of `[A-Za-z0-9_-]`). The booking row stores
the key and a SHA-256 of the request body, with `UNIQUE (user_id, idempotency_key)`. A replay with the
same body returns the stored booking with the same status code (201); a different body gets
`409 idempotency_key_reused`. Two concurrent requests with the same key race on the unique index: the
loser reads the winner's row and answers as a replay. No separate idempotency table or TTL: the key's
lifetime is the booking's.

### 4. Transactional outbox, relay as a separate process
The booking, its seats and an `outbox` row (`booking.created`) are inserted in one transaction. A relay
process (same image, `python -m app.relay`) loops: `SELECT … FOR UPDATE SKIP LOCKED LIMIT n` on unpublished
rows, publishes each to RabbitMQ with **publisher confirms** and `mandatory`, then sets `published_at` in the
same transaction. If publishing fails or the relay dies, the transaction rolls back and the rows stay
unpublished, so they're retried. `SKIP LOCKED` lets several relay replicas run without publishing the
same row twice concurrently. A crash *after* the broker confirmed but *before* the commit can publish a
row twice, so delivery is at-least-once and the worker must be idempotent (Phase 4).

The RabbitMQ topology (exchange, main queue, retry queues, dead-letter queue) is declared by a shared
function in `libs/common` that both the relay and the worker call, so their declarations can never disagree
(RabbitMQ rejects re-declaring a queue with different arguments). Since the relay declares the queue, the
first events aren't lost if the worker starts later.

### 5. Availability: DB + Redis, cached for 1 second
`GET /shows/{id}/availability` returns booked seat ids (from `booking_seats`) and held seat ids (from
`held:<show>`, expired members trimmed). It is cached in Redis db2 for `AVAILABILITY_CACHE_TTL_MS` (1 s)
and invalidated on every hold, release and confirmation by this replica. Seat maps poll it, so during a
flash sale it turns thousands of polls per second into one DB query per second per show.

## Consequences
- Double-selling needs both Redis and Postgres to fail in the same way; Postgres alone still prevents it.
- A booking is visible in "My bookings" before the event is published: the outbox decouples the two.
- Catalog becomes a runtime dependency of booking (holds and confirmations only).
- Duplicate `booking.created` messages are possible by design and handled by the worker.
