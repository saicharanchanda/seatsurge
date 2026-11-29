#!/usr/bin/env bash
# SeatSurge auth, end to end through Traefik: signup → login → /me → logout, showing the cookie and CSRF flow.
#
#   make up && ./scripts/auth-demo.sh
#
# Works in Git Bash on Windows and on Linux/macOS. Needs curl and Python 3 (to read JSON; no jq needed):
# python3, python or "py -3", whichever works. Override the target with AUTH_URL=http://host:port/api/auth.
set -euo pipefail
# shellcheck source=lib/python.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib/python.sh"   # sets PY

AUTH_URL="${AUTH_URL:-http://localhost:8080/api/auth}"
EMAIL="demo-$(date +%s)-$RANDOM@example.com"
PASSWORD="correct horse battery staple"
WORK="$(mktemp -d)"
JAR="$WORK/cookies.txt"
trap 'rm -rf "$WORK"' EXIT

bold() { printf '\n\033[1m%s\033[0m\n' "$*"; }
note() { printf '  \033[2m%s\033[0m\n' "$*"; }
json() { "${PY[@]}" -c "import sys, json; d = json.load(sys.stdin); print($1)"; }
mask() { sed -E 's/(sid=)([A-Za-z0-9_-]{6})[A-Za-z0-9_-]+/\1\2…(hidden)/g'; }

# request METHOD PATH [curl args...]: prints status + selected headers + body, sets $STATUS and $BODY.
request() {
  local method="$1" path="$2"; shift 2
  curl -s -X "$method" -b "$JAR" -c "$JAR" -D "$WORK/headers" -o "$WORK/body" "$@" "$AUTH_URL$path" || {
    echo "curl failed: is the stack up? (make up)" >&2; exit 1; }
  STATUS=$(head -1 "$WORK/headers" | awk '{print $2}')
  BODY=$(cat "$WORK/body")
  printf '  → HTTP %s\n' "$STATUS"
  grep -iE '^(set-cookie|x-request-id|retry-after):' "$WORK/headers" | tr -d '\r' | mask | sed 's/^/    /' || true
  [ -n "$BODY" ] && printf '    %s\n' "$BODY" | sed -E 's/("csrf_token":")([A-Za-z0-9_-]{6})[A-Za-z0-9_-]+/\1\2…/'
  return 0
}

expect() {
  if [ "$STATUS" != "$1" ]; then echo "  ✗ expected HTTP $1, got $STATUS" >&2; exit 1; fi
  printf '  \033[32m✓ %s\033[0m\n' "$2"
}

bold "0. Auth service up?  GET /healthz  (/readyz is internal: not routed by Traefik)"
request GET /healthz
expect 200 "process is up (liveness)"

bold "1. Sign up  POST /signup  ($EMAIL)"
request POST /signup -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"
expect 201 "account created (same generic answer even if the email already existed: no user enumeration)"

bold "2. Wrong password  POST /login"
request POST /login -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"not my password\"}"
expect 401 "generic 'Invalid email or password' (identical for unknown emails and locked accounts)"

bold "3. Log in  POST /login"
request POST /login -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"
expect 200 "logged in"
CSRF=$(printf '%s' "$BODY" | json 'd["csrf_token"]')
note "Set-Cookie sid=…: HttpOnly (JS can't read it), Secure, SameSite=Lax, Path=/ (all /api/* services), Max-Age = absolute lifetime"
note "csrf_token in the body: the SPA keeps it in memory and sends it as X-CSRF-Token on POST/PUT/PATCH/DELETE"
note "cookie jar now holds: $(grep -c sid "$JAR" || true) sid cookie"

bold "4. Who am I?  GET /me  (cookie only; GET needs no CSRF token)"
request GET /me
expect 200 "session found in Redis (sess:<sha256(sid)>), idle TTL refreshed"

bold "5. Admin route as a normal user  GET /admin/users/count"
request GET /admin/users/count
expect 403 "require_role('admin') blocks role=user"

bold "6. Log out WITHOUT the CSRF token  POST /logout"
request POST /logout
expect 403 "csrf_failed: a forged cross-site POST would carry the cookie but not the token"

bold "7. Log out WITH the CSRF token  POST /logout  -H 'X-CSRF-Token: …'"
request POST /logout -H "X-CSRF-Token: $CSRF"
expect 204 "session deleted in Redis, cookie cleared (Max-Age=0)"

bold "8. Who am I now?  GET /me"
request GET /me
expect 401 "the old session is gone server-side"

bold "Done. Every step behaved as expected."
