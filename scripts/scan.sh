#!/usr/bin/env bash
# Security scans with pinned Docker images (no local installs):
#   1. gitleaks: secrets in the whole git history
#   2. Trivy: OS + library vulnerabilities in every image the stack runs. Fails on CRITICAL (fixable) in
#      SeatSurge's own images; third-party images are reported but don't fail the run (fix = bump the tag)
#   3. ZAP baseline: passive scan of the running app through Traefik (needs `make up`)
# Reports go to scan-results/ (git-ignored). Summary: docs/results/security.md.
#
#   make scan            # all three
#   SKIP_ZAP=1 make scan # without the stack
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# shellcheck source=lib/python.sh
source scripts/lib/python.sh   # sets PY

GITLEAKS_IMAGE=zricethezav/gitleaks:v8.30.1
TRIVY_IMAGE=aquasec/trivy:0.76.2
ZAP_IMAGE=zaproxy/zap-stable:2.17.0
OUR_IMAGES=(seatsurge/auth:dev seatsurge/catalog:dev seatsurge/booking:dev seatsurge/worker:dev
            seatsurge/hello:dev seatsurge/frontend:dev)

mkdir -p scan-results
ROOT=$(pwd -W 2>/dev/null || pwd)
OUT=$(cd scan-results && (pwd -W 2>/dev/null || pwd))
export MSYS_NO_PATHCONV=1
failed=0
say() { printf '\n\033[1m%s\033[0m\n' "$*"; }

say "1. gitleaks: git history"
# The repo is mounted read-only and owned by another uid: tell git it's safe to read.
if docker run --rm -v "$ROOT:/repo:ro" -v "$OUT:/out" \
     -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0='*' \
     "$GITLEAKS_IMAGE" git /repo --redact --no-banner --report-format json --report-path /out/gitleaks.json; then
  echo "   no leaks in $(git rev-list --count HEAD) commits"
else
  echo "   LEAKS FOUND: see scan-results/gitleaks.json"; failed=1
fi

say "2. Trivy: images (HIGH and CRITICAL with a fix available)"
images=$(docker compose --env-file .env -f deploy/compose/docker-compose.yml --profile '*' config --images | sort -u)
printf '%-48s %8s %6s\n' IMAGE CRITICAL HIGH
for image in $images; do
  name=$(echo "$image" | tr '/:' '__')
  docker run --rm -v /var/run/docker.sock:/var/run/docker.sock -v seatsurge-trivy-cache:/root/.cache \
    -v "$OUT:/out" "$TRIVY_IMAGE" image --quiet --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed \
    --format json --output "/out/trivy-$name.json" "$image" >/dev/null 2>&1 || true
  read -r crit high < <("${PY[@]}" scripts/lib/trivy_counts.py "scan-results/trivy-$name.json" | tr -d '\r')
  printf '%-48s %8s %6s\n' "$image" "$crit" "$high"
  if [[ " ${OUR_IMAGES[*]} " == *" $image "* ]] && [ "$crit" != "0" ]; then failed=1; fi
done

if [ "${SKIP_ZAP:-0}" != "1" ]; then
  say "3. ZAP baseline: http://traefik:8080 (passive scan, ~1-2 min)"
  # -I: warnings don't fail the run (they are reviewed in docs/results/security.md); FAILs would.
  docker run --rm --network seatsurge_edge -v "$OUT:/zap/wrk" "$ZAP_IMAGE" \
    zap-baseline.py -t http://traefik:8080 -m 2 -I -r zap-baseline.html -J zap-baseline.json \
    | grep -E "^(PASS|WARN|FAIL|INFO)" | sed 's/^/   /' || failed=1
fi

say "Reports in scan-results/. $([ $failed = 0 ] && echo 'No blocking findings.' || echo 'BLOCKING FINDINGS above.')"
exit $failed
