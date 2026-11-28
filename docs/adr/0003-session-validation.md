# ADR-0003: How services validate sessions

- Status: Accepted
- Date: 2026-11-28

## Context
`auth` creates server-side sessions in Redis db0 and gives the browser an opaque `sid` cookie.
`catalog`, `booking` and later services must answer "who is this, and what role do they have?" on
every authenticated request. During a flash sale that is thousands of requests per second, almost all
of them to `booking`. Logout and lockout must take effect immediately.

## Options considered

### (a) Shared `libs/common` dependency reads the session from Redis directly
`current_user` / `require_role` in `libs/common` hash the cookie and `GETEX` the session key from
Redis db0, refreshing the sliding TTL in the same call.

### (b) Services call `auth`'s `/internal/session` endpoint, with a short cache
Each service sends the cookie to `GET /internal/session` on `auth` (not routed by Traefik) and caches
the answer for a few seconds.

| | (a) Shared lib → Redis | (b) `/internal/session` + cache |
|---|---|---|
| **Latency per request** | 1 Redis round trip (~0.3 ms in-cluster) | 1 HTTP hop to auth (~1–3 ms, more under load) + auth's own Redis call; a cache hit is ~0 |
| **Coupling** | The session *format* is a shared contract. It lives in `libs/common` (versioned `SessionData` model), so changing it means bumping the lib in every service | Loose: auth owns the storage and can change it freely; only the HTTP contract is shared |
| **Auth service down** | Existing sessions keep working everywhere; only signup/login/logout fail | Every authenticated request in every service fails or slows (auth is on the critical path and is a single point of failure) |
| **Redis down** | Authenticated requests fail (but booking locks and the cache are down too, so the system is degraded anyway) | Same: auth can't read sessions either |
| **Logout / lockout / role change** | Immediate: the key is deleted, and the next request sees nothing | Delayed by up to the cache TTL (e.g. 30 s), or you skip the cache and lose the latency benefit |
| **Load during a flash sale** | Spread over Redis, which is built for it | Every request in the system multiplies onto auth, which must scale with *total* traffic; cache expiry causes thundering herds |
| **Security** | Every service holds credentials for db0 and can *read* session data. Mitigations: keys are `sess:<sha256(sid)>` (a reader can't recover cookies), auth is the only writer, and per-service Redis ACL users limited to `GETEX` on `sess:*` | Only auth touches db0. But `/internal/*` now needs service-to-service authentication (shared secret or mTLS) |
| **On AKS** | Nothing new: services already reach Redis; NetworkPolicy unchanged; Azure Managed Redis supports ACLs | Extra ClusterIP + NetworkPolicy for `/internal`, HPA on auth sized for all traffic, and mTLS is easier with a service mesh |
| **Code to build** | One dependency in `libs/common` | An internal endpoint, its auth, a client with timeouts, retries and a cache in `libs/common` |

## Recommendation
**(a) Shared dependency reading Redis directly.** It keeps auth off the hot path of every request,
makes logout instant, and adds nothing new to run on AKS. To contain the coupling and security cost:

1. `auth` is the **only writer**: it creates, rotates and deletes sessions. The lib only reads and
   refreshes the TTL (`GETEX … EX`).
2. The session format is a **versioned Pydantic model** (`SessionData`, field `v`) in `libs/common`, so a format
   change is one place, and checked by tests in every service.
3. Redis keys are `sess:<sha256(sid)>`; the raw session id exists only in the cookie.
4. Per-service Redis ACL users (read and refresh only on `sess:*`) are added in Phase 7 hardening.

Choosing (a) does not rule out (b) later: if sessions ever move out of Redis, the lib's
`current_user` can switch to calling auth without changing service code.

## Decision
**(a)**, with all four safeguards above. Concretely:

- `libs/common` owns `SessionData` (versioned), the key function `sess:<sha256(sid)>`, and the
  FastAPI dependencies `current_session` (reads + slides the TTL, enforces CSRF on unsafe methods) and
  `require_role(...)`.
- `auth` owns every write: create on login, delete on logout, delete the old session on re-login (rotation).
- Sliding idle TTL (`SESSION_IDLE_TTL_S`) is refreshed on every authenticated request, capped by an
  absolute lifetime (`SESSION_ABSOLUTE_TTL_S`) measured from login. All services read the same values from env.
- Phase 7: per-service Redis ACL users that can only `GETEX`/`EXPIRE` on `sess:*`.

## Consequences
- Authenticated requests cost one Redis call and never depend on the auth service being up.
- Logout, lockout and rotation take effect on the next request in every service.
- A change to `SessionData` must be backwards compatible, or ship with a version bump that readers
  handle (`v` field). Unknown versions are treated as "not authenticated", never as an error.
- Until Phase 7, every service has the same Redis credentials, so a compromised service could read session
  records (user id, role, CSRF token), but not the session ids, which exist only as hashes in Redis.
