"""Catalog service: venues, seat maps, events and shows. Built from the services/hello template.

Read-heavy: public reads use cache-aside in Redis db1. Admin writes need role=admin (sessions are read
from Redis db0 via libs/common, ADR-0003) and invalidate the affected cache entries.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, health, public
from app.services.cache import CatalogCache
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
        state.redis_cache = create_redis(settings, db=settings.cache_redis_db)
        state.session_reader = SessionReader(
            state.redis_sessions, settings.session_idle_ttl_s, settings.session_absolute_ttl_s
        )
        state.cache = CatalogCache(
            state.redis_cache, settings.cache_event_list_ttl_s, settings.cache_show_ttl_s
        )
        logger.info("startup", extra={"db_pool_size": settings.db_pool_size})
        try:
            yield
        finally:
            await state.redis_cache.aclose()
            await state.redis_sessions.aclose()
            await state.db_engine.dispose()
            telemetry.shutdown_tracing()
            logger.info("shutdown")

    app = FastAPI(
        title="SeatSurge catalog",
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
    app.include_router(public.router)
    app.include_router(admin.router)
    return app


def __getattr__(name: str) -> FastAPI:
    # `uvicorn app.main:app` builds the app on first access; tests call create_app() directly.
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
