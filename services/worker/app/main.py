"""Worker: consumes booking.created (payment simulation → CONFIRMED + ticket, or FAILED + seats released)
and runs the expiry sweeper (ADR-0006).

Runs under uvicorn only to serve /healthz, /readyz and /metrics; the consumer and the sweeper are background
tasks started in the lifespan. SIGTERM → uvicorn shutdown → consumer cancelled, in-flight messages finish
and are acked, sweeper stops, connections close.
"""

import asyncio
import logging
import random
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI

from app.api import health
from app.services.consumer import BookingConsumer
from app.services.payments import SimulatedGateway
from app.services.processor import BookingProcessor, expire_stale
from app.settings import Settings, get_settings
from seatsurge_common import messaging, metrics, telemetry
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.logging import configure_logging
from seatsurge_common.middleware import RequestContextMiddleware
from seatsurge_common.redis import create_redis

logger = logging.getLogger(__name__)


async def sweep_forever(app: FastAPI, settings: Settings, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await expire_stale(
                app.state.session_factory,
                app.state.redis,
                timeout_s=settings.pending_payment_timeout_s,
                batch_size=settings.sweep_batch_size,
            )
        except Exception as exc:  # DB blip: try again next round
            logger.warning("sweep_failed", extra={"error": type(exc).__name__})
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=settings.sweep_interval_s)


def create_app(settings: Settings | None = None, *, start_background: bool = True) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.service_name, settings.environment, settings.log_level)
    telemetry.setup_tracing(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state = app.state
        state.settings = settings
        state.db_engine = create_engine(settings)
        telemetry.instrument_engine(state.db_engine, settings)
        state.session_factory = create_session_factory(state.db_engine)
        state.redis = create_redis(settings, db=settings.hold_redis_db)
        state.rabbit = await messaging.connect(settings, settings.service_name)
        gateway = SimulatedGateway(
            latency_ms_min=settings.payment_latency_ms_min,
            latency_ms_max=settings.payment_latency_ms_max,
            decline_rate=settings.payment_decline_rate,
            error_rate=settings.payment_error_rate,
            rng=random.Random(),  # noqa: S311 - simulation, not security
        )
        state.processor = BookingProcessor(state.session_factory, gateway, state.redis)
        state.consumer = BookingConsumer(
            state.rabbit,
            state.processor,
            prefetch=settings.worker_prefetch,
            max_attempts=settings.worker_max_attempts,
            drain_timeout_s=settings.worker_drain_timeout_s,
        )
        stop = asyncio.Event()
        sweeper: asyncio.Task[None] | None = None
        if start_background:
            await state.consumer.start()
            sweeper = asyncio.create_task(sweep_forever(app, settings, stop), name="expiry-sweeper")
        logger.info("startup", extra={"prefetch": settings.worker_prefetch})
        try:
            yield
        finally:
            stop.set()
            await state.consumer.stop()
            if sweeper is not None:
                with suppress(asyncio.CancelledError):
                    await asyncio.wait_for(sweeper, timeout=10)
            await state.rabbit.close()
            await state.redis.aclose()
            await state.db_engine.dispose()
            telemetry.shutdown_tracing()
            logger.info("shutdown")

    app = FastAPI(
        title="SeatSurge worker", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_middleware(RequestContextMiddleware)
    telemetry.instrument_app(app, settings)
    app.include_router(health.router)
    app.include_router(metrics.router)
    return app


def __getattr__(name: str) -> FastAPI:
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
