"""Prometheus metrics shared by services.

Counters live in the process-wide default registry and are exposed on ``/metrics`` (text format).
Phase 6 scrapes this endpoint with Grafana Alloy; Traefik does not route it publicly.
"""

from __future__ import annotations

from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

CACHE_HITS = Counter("cache_hits_total", "Cache lookups that found a value", ["cache"])
CACHE_MISSES = Counter("cache_misses_total", "Cache lookups that fell through to the database", ["cache"])
CACHE_ERRORS = Counter(
    "cache_errors_total", "Cache operations that failed (served from the database)", ["op"]
)

# RED metrics for every HTTP route (rate and errors from the _count by status, duration from the buckets).
# `route` is the route template (/bookings/{booking_id}), never the raw path, so cardinality stays bounded.
HTTP_REQUEST_DURATION = Histogram(
    "http_server_request_duration_seconds",
    "HTTP request duration by route template and status code",
    ["method", "route", "status"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 2.5, 5, 10),
)

router = APIRouter(tags=["metrics"], include_in_schema=False)


@router.get("/metrics")
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
