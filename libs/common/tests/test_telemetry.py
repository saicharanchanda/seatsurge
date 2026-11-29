"""Trace-context propagation helpers and the per-route RED histogram."""

import httpx
from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from prometheus_client import REGISTRY

from seatsurge_common.middleware import RequestContextMiddleware
from seatsurge_common.telemetry import context_from, current_trace_headers


def test_trace_context_round_trips_through_headers() -> None:
    tracer = TracerProvider().get_tracer("test")  # local provider: nothing global is touched
    with tracer.start_as_current_span("confirm") as span:
        headers = current_trace_headers()
    expected = span.get_span_context()

    assert headers["traceparent"].startswith(f"00-{expected.trace_id:032x}-{expected.span_id:016x}")
    restored = trace.get_current_span(context_from(headers)).get_span_context()
    assert (restored.trace_id, restored.span_id) == (expected.trace_id, expected.span_id)


def test_no_active_span_means_no_headers_and_empty_context() -> None:
    assert current_trace_headers() == {}
    assert not trace.get_current_span(context_from(None)).get_span_context().is_valid


def _count(route: str, status: str) -> float:
    value = REGISTRY.get_sample_value(
        "http_server_request_duration_seconds_count", {"method": "GET", "route": route, "status": status}
    )
    return value or 0.0


async def test_red_histogram_uses_route_templates_not_raw_paths() -> None:
    app = FastAPI()
    app.add_middleware(RequestContextMiddleware)

    @app.get("/bookings/{booking_id}")
    async def get_booking(booking_id: str) -> dict[str, str]:
        return {"id": booking_id}

    before_ok = _count("/bookings/{booking_id}", "200")
    before_missing = _count("unmatched", "404")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        await client.get("/bookings/1")
        await client.get("/bookings/2")
        await client.get("/no/such/path")
        await client.get("/healthz")  # not metered

    assert _count("/bookings/{booking_id}", "200") == before_ok + 2
    assert _count("unmatched", "404") == before_missing + 1


def test_sqlalchemy_instrumentation_records_sql_spans_on_this_sqlalchemy_version() -> None:
    # Guards the skip_dep_check in telemetry.instrument_engine: the instrumentation officially supports
    # SQLAlchemy < 2.1, so prove its hooks still produce spans on the version we run.
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor  # noqa: PLC0415
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: PLC0415
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter  # noqa: PLC0415
    from sqlalchemy import create_engine, text  # noqa: PLC0415

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    engine = create_engine("sqlite://")
    instrumentor = SQLAlchemyInstrumentor()
    instrumentor.instrument(engine=engine, tracer_provider=provider, skip_dep_check=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    finally:
        instrumentor.uninstrument()

    assert "SELECT" in [s.name for s in exporter.get_finished_spans()]
