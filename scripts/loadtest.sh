#!/usr/bin/env bash
# k6 flash sale against the running stack, then the SQL proof that no seat was sold twice.
#
#   make loadtest              # 1,000 users, 100 seats, one booking replica
#   make loadtest replicas=3   # same, with 3 booking replicas behind Traefik
#
# Steps: a fresh 100-seat show (catalog seed --flash-sale) → 1,000 users with one session each (auth CLI,
# local/test only) → k6 (grafana/k6 image, on the Compose edge network) → SQL checks in Postgres.
# Results: loadtest/results/flash-sale-<label>.json (k6 summary) and the SQL output printed below.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

K6_IMAGE=grafana/k6:1.8.3
REPLICAS="${REPLICAS:-1}"
VUS="${VUS:-1000}"
LABEL="${LABEL:-${REPLICAS}x-booking}"
COMPOSE=(docker compose --env-file .env -f deploy/compose/docker-compose.yml --profile core)

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

say "1. Booking replicas: $REPLICAS"
"${COMPOSE[@]}" up -d --wait --no-recreate --scale "booking=$REPLICAS" booking >/dev/null
"${COMPOSE[@]}" ps booking --format '   {{.Name}}  {{.Status}}'

say "2. A fresh flash-sale show with 100 seats"
SHOW_ID=$("${COMPOSE[@]}" run --rm --no-deps -T catalog python -m app.seed --flash-sale 2>/dev/null | tr -d '\r')
echo "   show $SHOW_ID"

say "3. $VUS users with one session each (auth CLI, local/test only)"
mkdir -p loadtest/results
"${COMPOSE[@]}" run --rm --no-deps -T auth python -m app.cli loadtest-sessions --count "$VUS" 2>/dev/null \
  >loadtest/k6/.sessions.json
echo "   $(grep -o '"sid"' loadtest/k6/.sessions.json | wc -l | tr -d ' ') sessions written to loadtest/k6/.sessions.json (git-ignored)"

say "4. k6: $VUS virtual users arrive within 10 s, then keep trying for 20 s"
K6_DIR=$(cd loadtest && (pwd -W 2>/dev/null || pwd))
MSYS_NO_PATHCONV=1 docker run --rm --network seatsurge_edge \
  -v "$K6_DIR/k6:/scripts:ro" -v "$K6_DIR/results:/results" \
  -e SHOW_ID="$SHOW_ID" -e LABEL="$LABEL" -e VUS="$VUS" -e BASE_URL=http://traefik:8080 \
  "$K6_IMAGE" run --quiet /scripts/flash-sale.js || echo "   (k6 exited non-zero: a threshold was crossed, see above)"

say "5. Proof: no seat sold twice (SQL in booking.booking_seats)"
sleep 3  # let in-flight confirmations commit
"${COMPOSE[@]}" exec -T postgres sh -c "psql -U \"\$POSTGRES_USER\" -d \"\$POSTGRES_DB\" -v show=$SHOW_ID" <<'SQL'
\echo '-- seats with more than one row (must be empty):'
SELECT seat_id, count(*) AS times_sold
  FROM booking.booking_seats WHERE show_id = :'show'
 GROUP BY seat_id HAVING count(*) > 1;
\echo '-- seats sold vs distinct seats vs capacity:'
SELECT count(*) AS seat_rows, count(DISTINCT seat_id) AS distinct_seats, 100 AS capacity
  FROM booking.booking_seats WHERE show_id = :'show';
\echo '-- bookings for this show by status (FAILED/EXPIRED release their seats):'
SELECT status, count(*) AS bookings, sum(amount_paise) / 100 AS rupees
  FROM booking.bookings WHERE show_id = :'show' GROUP BY status ORDER BY status;
SQL

say "Done. k6 summary: loadtest/results/flash-sale-$LABEL.json"
