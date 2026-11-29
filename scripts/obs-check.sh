#!/usr/bin/env bash
# Validate the Prometheus config and alert rules, then run the rule unit tests, with promtool from the
# pinned Prometheus image (no local install).   make obs-check
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

IMAGE=prom/prometheus:v3.16.0
# Windows (Git Bash) needs a Windows path for the bind mount; elsewhere pwd is fine.
DIR=$(cd deploy/compose/prometheus && (pwd -W 2>/dev/null || pwd))
run() { MSYS_NO_PATHCONV=1 docker run --rm --entrypoint promtool -v "$DIR:/etc/prometheus:ro" "$@"; }

run "$IMAGE" check rules /etc/prometheus/rules/seatsurge.yml
run -w /etc/prometheus/tests "$IMAGE" test rules seatsurge_test.yml
