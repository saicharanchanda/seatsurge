# Runbook: ServiceDown

**Alert:** Alloy couldn't scrape a service instance (`up == 0`) for 1 minute.

## Check
1. `make ps`: is the container restarting, exited or unhealthy?
2. `make logs s=<service>`: the last lines before the crash (traceback, OOM, config error).
3. `docker inspect <container> --format '{{.State.OOMKilled}}'`: killed for memory? Limits are in
   `deploy/compose/docker-compose.yml`.

## What each service's absence means
| Service | Effect while down |
|---|---|
| auth | No signup/login/logout. Existing sessions keep working everywhere (ADR-0003). |
| catalog | Browsing fails; new holds and confirmations fail (503 `catalog_unavailable`). |
| booking | No holds or bookings. Existing holds expire normally. |
| booking-relay | Bookings created but not published: see [outbox-lag.md](outbox-lag.md). |
| worker | Payments wait in the queue; nothing is lost; the payment-lag alert follows. |

## Fix
Fix the cause shown in the logs, then `docker compose ... up -d <service>`. All services are stateless:
restarting is always safe.
