"""Prometheus metrics shared by services.

Counters live in the process-wide default registry and are exposed on ``/metrics`` (text format).
Phase 6 scrapes this endpoint with Grafana Alloy; Traefik does not route it publicly.
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest

CACHE_HITS = Counter("cache_hits_total", "Cache lookups that found a value", ["cache"])
CACHE_MISSES = Counter("cache_misses_total", "Cache lookups that fell through to the database", ["cache"])
CACHE_ERRORS = Counter(
    "cache_errors_total", "Cache operations that failed (served from the database)", ["op"]
)

router = APIRouter(tags=["metrics"], include_in_schema=False)


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
