# ADR-0004: Catalog cache keys and invalidation

- Status: Accepted
- Date: 2026-11-28

## Context
Catalog reads (event lists, show detail with a 100–300 seat map) dominate traffic, especially when a
popular show opens. They are cached in Redis db1 (cache-aside). Admin edits must be visible on the next
read: a price change that is served stale for minutes would sell seats at the wrong price.

Event lists are keyed by their filters (city, category, language, dates, page, size), so one edit can
affect an unbounded set of cached keys.

## Options considered
1. **TTL only.** Simple, but edits stay invisible for up to the TTL.
2. **Track and delete every list key** (e.g. a Redis set of list keys per event). Exact, but needs
   bookkeeping on every write, and `SCAN`/`KEYS` patterns are slow and unsafe under load.
3. **Generation key for lists, explicit delete for show detail.** Lists are stored under
   `catalog:v1:events:<generation>:<hash(filters)>`. An admin write that can change any list does one
   `INCR catalog:v1:events:gen`, and readers then only look up keys of the new generation. Show detail
   has one key per show, `catalog:v1:show:<id>`, deleted when that show or its event changes.

## Decision
Option 3. TTLs stay short (lists 60 s, show detail 300 s) only as a safety net for a missed invalidation.
Invalidation runs after the DB commit. A reader that raced the write may store a stale list under the
*old* generation, which is never read again. If Redis is unavailable, reads go to Postgres, and failures
are counted in `cache_errors_total`.

## Consequences
- Any list-affecting write invalidates *all* cached lists. That's acceptable: admin writes are rare
  compared with reads, and the next read of each list repopulates it.
- Old-generation keys are orphaned until their TTL expires: a little memory, no correctness cost.
- Show detail stays precise per show. Availability (held/booked seats) is not part of this payload. It
  will come from booking with its own very short TTL (Phase 3), so seat-map caching never shows a sold
  seat as free for long.
