"""Hello service: the template every SeatSurge service starts from.

Wiring order matters: logging first (so start-up errors are JSON too), then the app, error
handlers, and the request-context middleware. Clients are created in ``lifespan`` and closed on
shutdown, so SIGTERM drains in-flight requests and releases connections cleanly.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import greeting, health
from app.settings import Settings, get_settings
from seatsurge_common import metrics, telemetry
from seatsurge_common.db import create_engine
from seatsurge_common.errors import ErrorResponse, install_error_handlers
from seatsurge_common.logging import configure_logging
from seatsurge_common.middleware import RequestContextMiddleware
from seatsurge_common.redis import create_redis

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.service_name, settings.environment, settings.log_level)
    telemetry.setup_tracing(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        # Creating these does not connect yet; connections open lazily from the pools.
        app.state.db_engine = create_engine(settings)
        telemetry.instrument_engine(app.state.db_engine, settings)
        app.state.redis = create_redis(settings)
        logger.info("startup", extra={"db_pool_size": settings.db_pool_size})
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.db_engine.dispose()
            telemetry.shutdown_tracing()
            logger.info("shutdown")

    app = FastAPI(
        title=f"SeatSurge {settings.service_name}",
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
    app.include_router(greeting.router)
    return app


def __getattr__(name: str) -> FastAPI:
    # `uvicorn app.main:app` builds the app on first access, so importing this module in tests
    # doesn't require production env vars.
    if name == "app":
        application = create_app()
        globals()["app"] = application
        return application
    raise AttributeError(name)
