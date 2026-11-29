"""Auth service: signup, login, logout, /me and roles. Built from the services/hello template.

Clients are created in ``lifespan`` and closed on shutdown, so SIGTERM drains cleanly.
Two Redis clients, one per purpose: db0 sessions (shared contract, ADR-0003) and db3 rate limits.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, auth, health
from app.services.passwords import Passwords
from app.services.ratelimit import RateLimiter
from app.services.sessions import SessionWriter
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
        app.state.settings = settings
        state = app.state
        state.db_engine = create_engine(settings)
        telemetry.instrument_engine(state.db_engine, settings)
        state.session_factory = create_session_factory(state.db_engine)
        state.redis_sessions = create_redis(settings, db=settings.session_redis_db)
        state.redis_ratelimit = create_redis(settings, db=settings.ratelimit_redis_db)
        state.session_reader = SessionReader(
            state.redis_sessions, settings.session_idle_ttl_s, settings.session_absolute_ttl_s
        )
        state.session_writer = SessionWriter(
            state.redis_sessions, settings.session_idle_ttl_s, settings.session_absolute_ttl_s
        )
        state.rate_limiter = RateLimiter(state.redis_ratelimit)
        state.passwords = Passwords(
            settings.argon2_time_cost, settings.argon2_memory_kib, settings.argon2_parallelism
        )
        logger.info("startup", extra={"db_pool_size": settings.db_pool_size})
        try:
            yield
        finally:
            await state.redis_ratelimit.aclose()
            await state.redis_sessions.aclose()
            await state.db_engine.dispose()
            telemetry.shutdown_tracing()
            logger.info("shutdown")

    app = FastAPI(
        title="SeatSurge auth",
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
    app.include_router(auth.router)
    app.include_router(admin.router)
    return app


def __getattr__(name: str) -> FastAPI:
    # `uvicorn app.main:app` builds the app on first access; tests call create_app() directly.
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
