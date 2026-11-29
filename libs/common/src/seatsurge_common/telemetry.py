"""OpenTelemetry tracing for every service (ADR-0007).

- Traces go over OTLP/HTTP to Grafana Alloy (``OTEL_EXPORTER_OTLP_ENDPOINT``), which forwards them to Tempo.
- Auto-instrumentation: FastAPI (server spans), SQLAlchemy, Redis, httpx (booking → catalog) and aio-pika.
- Log lines carry ``trace_id``/``span_id`` of the active span (see :mod:`seatsurge_common.logging`).
- Metrics stay on prometheus_client (``/metrics``, scraped by Alloy); see :mod:`seatsurge_common.metrics`.

RabbitMQ hop: the booking service stores the W3C ``traceparent`` of the confirm request in the outbox row
(:func:`current_trace_headers`); the relay publishes under a span parented on it (:func:`context_from`), and
the worker continues from the message headers, so one booking is one trace across booking → relay → worker.

Off by default (``OTEL_ENABLED=false``): tests and tools don't need a collector.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI
from opentelemetry import propagate, trace
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.aio_pika import AioPikaInstrumentor
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from sqlalchemy.ext.asyncio import AsyncEngine

from seatsurge_common.settings import ServiceSettings

logger = logging.getLogger(__name__)

# Health checks and scrapes would drown the real traffic in Tempo.
EXCLUDED_URLS = "healthz,readyz,metrics"

_provider: TracerProvider | None = None


def setup_tracing(settings: ServiceSettings, component: str | None = None) -> TracerProvider | None:
    """Install the global tracer provider once per process. Returns None when tracing is disabled."""
    global _provider  # noqa: PLW0603 - one provider per process, by OpenTelemetry's design
    if not settings.otel_enabled:
        return None
    if _provider is not None:
        return _provider
    name = settings.service_name if component is None else f"{settings.service_name}-{component}"
    resource = Resource.create(
        {
            "service.name": name,
            "service.namespace": "seatsurge",
            "deployment.environment": settings.environment,
        }
    )
    provider = TracerProvider(
        resource=resource, sampler=ParentBased(TraceIdRatioBased(settings.otel_sample_ratio))
    )
    exporter = OTLPSpanExporter(
        endpoint=f"{settings.otel_exporter_otlp_endpoint.rstrip('/')}/v1/traces", timeout=5
    )
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    RedisInstrumentor().instrument()
    HTTPXClientInstrumentor().instrument()
    AioPikaInstrumentor().instrument()
    _provider = provider
    logger.info(
        "tracing_enabled", extra={"endpoint": settings.otel_exporter_otlp_endpoint, "otel_service": name}
    )
    return provider


def instrument_app(app: FastAPI, settings: ServiceSettings) -> None:
    if settings.otel_enabled:
        FastAPIInstrumentor.instrument_app(app, excluded_urls=EXCLUDED_URLS)


def instrument_engine(engine: AsyncEngine, settings: ServiceSettings) -> None:
    if settings.otel_enabled:
        # The instrumentation declares support up to SQLAlchemy < 2.1 and would silently do nothing on
        # 2.1. Its event hooks (before/after_cursor_execute) are unchanged in 2.1, so skip the version
        # gate; test_telemetry.py checks that SQL spans really appear.
        SQLAlchemyInstrumentor().instrument(engine=engine.sync_engine, skip_dep_check=True)


def shutdown_tracing() -> None:
    """Flush buffered spans (called from the lifespan shutdown)."""
    if _provider is not None:
        _provider.force_flush(timeout_millis=3000)


def current_trace_headers() -> dict[str, str]:
    """W3C trace context of the active span, for storing with an outbox event or a message."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    return carrier


def context_from(headers: Mapping[str, Any] | None) -> Context:
    """The trace context carried by message/outbox headers (empty context if there is none)."""
    carrier = {k: str(v) for k, v in (headers or {}).items()}
    return propagate.extract(carrier)


def tracer(name: str) -> trace.Tracer:
    return trace.get_tracer(name)
