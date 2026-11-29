"""Booking service: seat holds (Redis db2 locks), bookings (Postgres transaction) and availability.

Built from the services/hello template. Sessions are read from Redis db0 via libs/common (ADR-0003);
shows come from catalog's internal URL (ADR-0005). The outbox relay is a separate process: app.relay.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from app.api import bookings, health
from app.services.bookings import AvailabilityCache
from app.services.catalog_client import CatalogClient
from app.services.holds import HoldStore
from app.settings import Settings, get_settings
from seatsurge_common import metrics, telemetry
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.errors import ErrorResponse, install_error_handlers
from seatsurge_common.logging import configure_logging
from seatsurge_common.middleware import RequestContextMiddleware
from seatsurge_common.redis import create_redis
from seatsurge_common.sessions import SessionReader

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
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
        state.redis_sessions = create_redis(settings, db=settings.session_redis_db)
        state.redis_holds = create_redis(settings, db=settings.hold_redis_db)
        state.session_reader = SessionReader(
            state.redis_sessions, settings.session_idle_ttl_s, settings.session_absolute_ttl_s
        )
        state.holds = HoldStore(state.redis_holds, settings.hold_ttl_s)
        state.availability_cache = AvailabilityCache(state.redis_holds, settings.availability_cache_ttl_ms)
        state.catalog_http = httpx.AsyncClient(
            base_url=settings.catalog_url, timeout=settings.catalog_timeout_s
        )
        state.catalog = CatalogClient(state.catalog_http, settings.catalog_show_cache_s)
        logger.info("startup", extra={"db_pool_size": settings.db_pool_size})
        try:
            yield
        finally:
            await state.catalog_http.aclose()
            await state.redis_holds.aclose()
            await state.redis_sessions.aclose()
            await state.db_engine.dispose()
            telemetry.shutdown_tracing()
            logger.info("shutdown")

    app = FastAPI(
        title="SeatSurge booking",
        version="0.1.0",
        root_path=settings.root_path,
        lifespan=lifespan,
        **settings.api_docs(),
        responses={"4XX": {"model": ErrorResponse}, "5XX": {"model": ErrorResponse}},
    )
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    telemetry.instrument_app(app, settings)
    app.include_router(health.router)
    app.include_router(metrics.router)
    app.include_router(bookings.router)
    app.include_router(bookings.admin_router)
    return app


def __getattr__(name: str) -> FastAPI:
    # `uvicorn app.main:app` builds the app on first access; tests call create_app() directly.
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
