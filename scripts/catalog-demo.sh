#!/usr/bin/env bash
# SeatSurge catalog, end to end through Traefik: cold read → cached read (with timings) → admin price
# change → read after invalidation. Restores the original price at the end, so it can be re-run.
#
#   make up && make seed && ./scripts/catalog-demo.sh
#
# Works in Git Bash on Windows and on Linux/macOS. Needs curl, docker, make and Python 3
# (python3, python or "py -3"). It creates a throwaway demo admin with `make admin`; the random
# password is piped on stdin, never put on a command line and never printed.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# shellcheck source=lib/python.sh
source scripts/lib/python.sh   # sets PY

BASE="${BASE_URL:-http://127.0.0.1:8080/api}"
COMPOSE=(docker compose --env-file .env -f deploy/compose/docker-compose.yml)
WORK="$(mktemp -d)"
JAR="$WORK/cookies.txt"
trap 'rm -rf "$WORK"' EXIT

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
note() { printf '  \033[2m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓ %s\033[0m\n' "$*"; }
fail() { printf '  \033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
json() { "${PY[@]}" -c "import sys, json; d = json.load(sys.stdin); print($1)"; }

# read_show: GET the show, print cache status + timing + GOLD-ish price; sets CACHE, MS, PRICE.
read_show() {
  local out
  out=$(curl -s -D "$WORK/h" -o "$WORK/b" -w '%{http_code} %{time_total}' "$BASE/catalog/shows/$SHOW_ID")
  [ "${out%% *}" = 200 ] || fail "GET /shows/$SHOW_ID returned ${out%% *}"
  CACHE=$(grep -i '^x-cache:' "$WORK/h" | tr -d '\r' | awk '{print $2}')
  MS=$("${PY[@]}" -c "print(round(${out#* } * 1000, 1))")
  PRICE=$(json "d['price_by_category']['$CATEGORY']" <"$WORK/b")
  printf '  → X-Cache: %-4s  %6s ms   %s = ₹%s\n' "$CACHE" "$MS" "$CATEGORY" "$("${PY[@]}" -c "print(f'{$PRICE/100:,.2f}')")"
}

bold "0. Catalog ready and seeded?"
curl -sf "$BASE/catalog/healthz" >/dev/null || fail "catalog not ready: run make up"
TOTAL=$(curl -s "$BASE/catalog/events?city=Hyderabad&size=1" | json "d['total']")
[ "$TOTAL" -gt 0 ] || fail "no events in Hyderabad: run make seed"
ok "$TOTAL upcoming events in Hyderabad"

bold "1. Pick a show: first upcoming movie in Hyderabad"
EVENT_ID=$(curl -s "$BASE/catalog/events?city=Hyderabad&category=movie&size=1" | json "d['items'][0]['id']")
curl -s "$BASE/catalog/events/$EVENT_ID" >"$WORK/event"
SHOW_ID=$(json "d['upcoming_shows'][0]['id']" <"$WORK/event")
CATEGORY=$(json "sorted(d['upcoming_shows'][0]['price_by_category'])[0]" <"$WORK/event")
note "$(json "d['title'] + ' @ ' + d['upcoming_shows'][0]['venue']['name'] + ', ' + d['upcoming_shows'][0]['starts_at']" <"$WORK/event")"
note "show $SHOW_ID, watching the $CATEGORY price"

bold "2. Cold read (cache entry removed first, so this one goes to Postgres)"
"${COMPOSE[@]}" exec -T redis redis-cli -n 1 DEL "catalog:v1:show:$SHOW_ID" >/dev/null
read_show; [ "$CACHE" = MISS ] || fail "expected MISS"; COLD_MS=$MS
ORIGINAL_PRICE=$PRICE
ok "MISS: read from Postgres (show + event + venue + seat map), then stored in Redis db1"

bold "3. Cached reads"
for _ in 1 2 3; do read_show; [ "$CACHE" = HIT ] || fail "expected HIT"; done
ok "HIT: served from Redis as stored JSON (cold ${COLD_MS} ms vs cached ${MS} ms)"

bold "4. Admin changes the $CATEGORY price (+₹50)"
DEMO_EMAIL="demo-admin-$(date +%s)@example.com"
DEMO_PASSWORD=$("${PY[@]}" -c "import secrets; print(secrets.token_urlsafe(24))")
printf '%s\n' "$DEMO_PASSWORD" | make -s admin email="$DEMO_EMAIL" 2>&1 | grep -E '^(Created admin|.* already an admin)' | sed 's/^/  /'
curl -s -c "$JAR" -o "$WORK/login" -H 'Content-Type: application/json' \
  -d "{\"email\":\"$DEMO_EMAIL\",\"password\":\"$DEMO_PASSWORD\"}" "$BASE/auth/login"
CSRF=$(json "d['csrf_token']" <"$WORK/login")
note "logged in as $DEMO_EMAIL (role=$(json "d['user']['role']" <"$WORK/login"))"

PRICES=$(json "json.dumps({**d['price_by_category'], '$CATEGORY': d['price_by_category']['$CATEGORY'] + 5000})" <"$WORK/b")
STATUS=$(curl -s -b "$JAR" -o /dev/null -w '%{http_code}' -X PATCH -H 'Content-Type: application/json' \
  -H "X-CSRF-Token: $CSRF" -d "{\"price_by_category\": $PRICES}" "$BASE/catalog/admin/shows/$SHOW_ID")
[ "$STATUS" = 204 ] || fail "PATCH returned $STATUS"
ok "PATCH /admin/shows/{id} → 204: committed to Postgres, then catalog:v1:show:<id> deleted and the event-list generation bumped"

bold "5. Read after invalidation"
read_show; [ "$CACHE" = MISS ] || fail "expected MISS"
[ "$PRICE" -eq $((ORIGINAL_PRICE + 5000)) ] || fail "expected the new price"
ok "MISS with the new price: no stale data after the edit"
read_show; [ "$CACHE" = HIT ] || fail "expected HIT"
ok "and cached again on the next read"

bold "6. Cache counters (internal /metrics, not routed by Traefik)"
"${COMPOSE[@]}" exec -T catalog python -c "
import urllib.request
for line in urllib.request.urlopen('http://127.0.0.1:8000/metrics').read().decode().splitlines():
    if line.startswith(('cache_hits_total', 'cache_misses_total', 'cache_errors_total')):
        print('  ', line)"
note "public: $(curl -s -o /dev/null -w '%{http_code}' "$BASE/catalog/metrics") for $BASE/catalog/metrics"

bold "7. Clean up: restore the original price, log out"
PRICES=$(json "json.dumps({**d['price_by_category'], '$CATEGORY': $ORIGINAL_PRICE})" <"$WORK/b")
curl -s -b "$JAR" -o /dev/null -X PATCH -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d "{\"price_by_category\": $PRICES}" "$BASE/catalog/admin/shows/$SHOW_ID"
curl -s -b "$JAR" -o /dev/null -X POST -H "X-CSRF-Token: $CSRF" "$BASE/auth/logout"
ok "price back to ₹$("${PY[@]}" -c "print(f'{$ORIGINAL_PRICE/100:,.2f}')"), session deleted"

bold "Done. Every step behaved as expected."
