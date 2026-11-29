#!/usr/bin/env bash
# SeatSurge booking, end to end through Traefik: two users race for the same seat (one wins, one gets
# 409), the winner confirms with an Idempotency-Key, a replay returns the same booking, availability shows
# the seat as booked, and the booking is followed until the worker confirms or fails it (Phase 4).
#
#   make up && make seed && ./scripts/booking-demo.sh
#
# Works in Git Bash on Windows and on Linux/macOS. Needs curl and Python 3 (python3, python or "py -3").
# Creates two throwaway accounts (demo-<timestamp>-a/b@example.com) with random passwords that are never
# printed. Signup is rate-limited per IP (SIGNUP_IP_LIMIT per hour), so run it a few times an hour at most.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# shellcheck source=lib/python.sh
source scripts/lib/python.sh   # sets PY
export PYTHONIOENCODING=utf-8   # ₹ on Windows consoles

BASE="${BASE_URL:-http://127.0.0.1:8080/api}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
note() { printf '  \033[2m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓ %s\033[0m\n' "$*"; }
fail() { printf '  \033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
json() { "${PY[@]}" -c "import sys, json; d = json.load(sys.stdin); print($1)"; }
rupees() { "${PY[@]}" -c "print(f'₹{$1/100:,.2f}')"; }

# login NAME: sign up + log in a fresh user; cookie jar in $WORK/NAME.jar, CSRF token in $WORK/NAME.csrf.
login() {
  local name=$1 email password status
  email="demo-$(date +%s)-$name@example.com"
  password=$("${PY[@]}" -c "import secrets; print(secrets.token_urlsafe(18))")
  status=$(curl -s -o "$WORK/signup" -w '%{http_code}' -H 'Content-Type: application/json' \
    -d "{\"email\":\"$email\",\"password\":\"$password\"}" "$BASE/auth/signup")
  [ "$status" = 201 ] || fail "signup returned $status (429 = signup rate limit: wait, or raise SIGNUP_IP_LIMIT)"
  curl -s -c "$WORK/$name.jar" -o "$WORK/$name.login" -H 'Content-Type: application/json' \
    -d "{\"email\":\"$email\",\"password\":\"$password\"}" "$BASE/auth/login"
  json "d['csrf_token']" <"$WORK/$name.login" >"$WORK/$name.csrf"
  note "$name = $email"
}

# call NAME METHOD PATH [curl args]: authenticated request; body in $WORK/out, status printed.
call() {
  local name=$1 method=$2 path=$3; shift 3
  curl -s -b "$WORK/$name.jar" -o "$WORK/out" -w '%{http_code}' -X "$method" \
    -H "X-CSRF-Token: $(cat "$WORK/$name.csrf")" -H 'Content-Type: application/json' "$@" "$BASE$path"
}

bold "0. Stack ready and seeded?"
for svc in auth catalog booking; do
  curl -sf "$BASE/$svc/healthz" >/dev/null || fail "$svc not ready: run make up"
done
EVENT_ID=$(curl -s "$BASE/catalog/events?city=Hyderabad&category=movie&size=1" | json "d['items'][0]['id'] if d['items'] else ''")
[ -n "$EVENT_ID" ] || fail "no events: run make seed"
SHOW_ID=$(curl -s "$BASE/catalog/events/$EVENT_ID" | json "d['upcoming_shows'][0]['id']")
curl -s "$BASE/catalog/shows/$SHOW_ID" >"$WORK/show"
curl -s "$BASE/booking/shows/$SHOW_ID/availability" >"$WORK/avail"
# Both documents on stdin, one per line (Windows Python can't open Git Bash's /tmp paths).
SEAT_ID=$({ cat "$WORK/show"; echo; cat "$WORK/avail"; } | "${PY[@]}" -c "
import sys, json
show, avail = (json.loads(line) for line in sys.stdin.read().splitlines())
taken = set(avail['booked']) | set(avail['held'])
print(next(s['id'] for s in show['seats'] if s['id'] not in taken))")
SEAT_LABEL=$(json "next(f\"{s['section']} {s['row']}{s['number']} ({s['category']})\" for s in d['seats'] if s['id'] == '$SEAT_ID')" <"$WORK/show")
ok "show $SHOW_ID, free seat $SEAT_LABEL"

bold "1. Two users sign up and log in"
login alice
login bob

bold "2. Both try to hold the same seat at the same moment"
BODY="{\"show_id\":\"$SHOW_ID\",\"seat_ids\":[\"$SEAT_ID\"]}"
for name in alice bob; do
  ( curl -s -b "$WORK/$name.jar" -o "$WORK/$name.hold" -w '%{http_code}' -X POST \
      -H "X-CSRF-Token: $(cat "$WORK/$name.csrf")" -H 'Content-Type: application/json' \
      -d "$BODY" "$BASE/booking/holds" >"$WORK/$name.status" ) &
done
wait
A=$(cat "$WORK/alice.status"); B=$(cat "$WORK/bob.status")
note "alice → $A   bob → $B"
if [ "$A" = 201 ] && [ "$B" = 409 ]; then WINNER=alice; LOSER=bob
elif [ "$B" = 201 ] && [ "$A" = 409 ]; then WINNER=bob; LOSER=alice
else fail "expected exactly one 201 and one 409"; fi
ok "$WINNER won the seat (Lua script: SET NX PX on every seat, all-or-nothing)"
ok "$LOSER got 409 $(json "d['error']['code']" <"$WORK/$LOSER.hold")"
HOLD_ID=$(json "d['hold_id']" <"$WORK/$WINNER.hold")
note "hold $HOLD_ID expires at $(json "d['expires_at']" <"$WORK/$WINNER.hold")"

bold "3. Availability while held"
curl -s "$BASE/booking/shows/$SHOW_ID/availability" | json "'held' if '$SEAT_ID' in d['held'] else 'NOT HELD'" | grep -q '^held$' \
  || fail "seat should be listed as held"
ok "seat listed under held"

bold "4. $WINNER confirms  POST /bookings  (Idempotency-Key)"
KEY="demo-$("${PY[@]}" -c "import uuid; print(uuid.uuid4().hex)")"
STATUS=$(call "$WINNER" POST /booking/bookings -H "Idempotency-Key: $KEY" -d "{\"hold_id\":\"$HOLD_ID\"}")
[ "$STATUS" = 201 ] || fail "confirm returned $STATUS: $(cat "$WORK/out")"
cp "$WORK/out" "$WORK/booking"
BOOKING_ID=$(json "d['id']" <"$WORK/booking")
ok "201 booking $BOOKING_ID, status $(json "d['status']" <"$WORK/booking"), amount $(rupees "$(json "d['amount_paise']" <"$WORK/booking")")"
note "one transaction: bookings + booking_seats (UNIQUE show_id, seat_id) + outbox row"

bold "5. Retry with the same Idempotency-Key (e.g. the client timed out)"
STATUS=$(call "$WINNER" POST /booking/bookings -H "Idempotency-Key: $KEY" -d "{\"hold_id\":\"$HOLD_ID\"}")
[ "$STATUS" = 201 ] && [ "$(json "d['id']" <"$WORK/out")" = "$BOOKING_ID" ] || fail "replay should return the same booking"
ok "201 with the same booking id: no second booking"
STATUS=$(call "$WINNER" POST /booking/bookings -H "Idempotency-Key: $KEY" -d '{"hold_id":"another-hold"}')
[ "$STATUS" = 409 ] || fail "same key + different body should be 409, got $STATUS"
ok "same key with a different body → 409 $(json "d['error']['code']" <"$WORK/out")"

bold "6. $LOSER tries again now that the seat is sold"
STATUS=$(call "$LOSER" POST /booking/holds -d "$BODY")
[ "$STATUS" = 409 ] || fail "expected 409, got $STATUS"
ok "409 $(json "d['error']['code']" <"$WORK/out")"
STATUS=$(call "$LOSER" GET "/booking/bookings/$BOOKING_ID")
[ "$STATUS" = 404 ] || fail "another user's booking should be 404, got $STATUS"
ok "and cannot see $WINNER's booking (404)"

bold "7. Availability after the sale"
curl -s "$BASE/booking/shows/$SHOW_ID/availability" | json "'booked' if '$SEAT_ID' in d['booked'] else 'NOT BOOKED'" | grep -q '^booked$' \
  || fail "seat should be listed as booked"
ok "seat listed under booked"

bold "8. Follow the booking (outbox relay → RabbitMQ → worker)"
FINAL=""
for _ in $(seq 1 30); do
  call "$WINNER" GET "/booking/bookings/$BOOKING_ID" >/dev/null
  STATE=$(json "d['status']" <"$WORK/out")
  if [ "$STATE" != PENDING_PAYMENT ]; then FINAL=$STATE; break; fi
  sleep 1
done
case "$FINAL" in
  CONFIRMED) ok "CONFIRMED, ticket $(json "d['ticket']['code']" <"$WORK/out")" ;;
  FAILED)    ok "FAILED (simulated payment failure): seat released"
             curl -s "$BASE/booking/shows/$SHOW_ID/availability" | json "'free' if '$SEAT_ID' not in d['booked'] else 'still booked'" ;;
  "")        note "still PENDING_PAYMENT after 30 s: is the worker running? (make logs s=worker)" ;;
  *)         ok "$FINAL" ;;
esac

bold "Done."
