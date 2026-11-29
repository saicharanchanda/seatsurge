"""Outbox relay process: ``uvicorn app.relay:app`` (same image as the API, different command).

Serves only /healthz, /readyz (Postgres + RabbitMQ) and /metrics; the relay loop runs as a background
task. On SIGTERM uvicorn runs the lifespan shutdown: the loop finishes its current batch, then stops.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from functools import partial

from fastapi import FastAPI, Request

from app.api import health
from app.api.deps import readiness_checks
from app.services.health import Check
from app.services.relay import OutboxRelay, RabbitPublisher
from app.settings import Settings, get_settings
from seatsurge_common import db, messaging, metrics, telemetry
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.logging import configure_logging
from seatsurge_common.middleware import RequestContextMiddleware

logger = logging.getLogger(__name__)


def relay_readiness(request: Request) -> dict[str, Check]:
    state = request.app.state
    settings: Settings = state.settings
    return {
        "postgres": partial(
            db.ping,
            state.db_engine,
            timeout_s=settings.readiness_db_attempt_timeout_s,
            retries=settings.readiness_db_retries,
        ),
        "rabbitmq": partial(messaging.ping, state.rabbit),
    }


def create_relay_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(f"{settings.service_name}-relay", settings.environment, settings.log_level)
    telemetry.setup_tracing(settings, component="relay")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        state = app.state
        state.settings = settings
        state.db_engine = create_engine(settings)
        telemetry.instrument_engine(state.db_engine, settings)
        session_factory = create_session_factory(state.db_engine)
        state.rabbit = await messaging.connect(settings, f"{settings.service_name}-relay")
        publisher = RabbitPublisher(state.rabbit, settings.rabbitmq_timeout_s)
        await publisher.start()
        relay = OutboxRelay(
            session_factory,
            publisher,
            batch_size=settings.relay_batch_size,
            idle_sleep_s=settings.relay_idle_sleep_s,
            error_backoff_s=settings.relay_error_backoff_s,
        )
        stop = asyncio.Event()
        task = asyncio.create_task(relay.run(stop), name="outbox-relay")
        try:
            yield
        finally:
            stop.set()
            with suppress(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=15)
            await state.rabbit.close()
            await state.db_engine.dispose()
            telemetry.shutdown_tracing()

    app = FastAPI(title="SeatSurge booking relay", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_middleware(RequestContextMiddleware)
    telemetry.instrument_app(app, settings)
    app.include_router(health.router)
    app.include_router(metrics.router)
    app.dependency_overrides[readiness_checks] = relay_readiness
    return app


def __getattr__(name: str) -> FastAPI:
    if name == "app":
        application = create_relay_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
