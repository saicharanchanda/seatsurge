"""Async SQLAlchemy engine and session factory.

One engine (= one connection pool) per process, created at start-up and disposed on shutdown.
Sessions are short-lived: one per request or unit of work.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from seatsurge_common.settings import ServiceSettings

logger = logging.getLogger(__name__)


def create_engine(settings: ServiceSettings) -> AsyncEngine:
    """Create the pooled engine. Pool size comes from env so it can be tuned per replica count."""
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_pre_ping=True,  # test a pooled connection before use; replace it if Postgres dropped it
        pool_recycle=settings.db_pool_recycle_s,  # never hand out a connection that sat idle for ages
        connect_args={
            "timeout": settings.db_connect_timeout_s,
            "server_settings": {"application_name": settings.service_name},
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: objects stay usable after commit (needed with async, no lazy reloads).
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def session_scope(factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """Yield a session; roll back on error. Use as a FastAPI dependency body."""
    async with factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise


async def ping(engine: AsyncEngine, timeout_s: float = 2.0, retries: int = 1) -> None:
    """Raise if Postgres is unreachable. Used by ``/readyz``.

    Each attempt has its own timeout, and a failed or slow attempt is retried ``retries`` times.
    A single slow first connection (e.g. after a long idle period) must not mark a healthy replica
    as not ready: Kubernetes would take it out of rotation for nothing.
    """
    last_error: BaseException | None = None
    for attempt in range(1, retries + 2):
        try:
            async with asyncio.timeout(timeout_s):
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
            return
        except (TimeoutError, OSError, SQLAlchemyError) as exc:
            last_error = exc
            logger.warning("db_ping_failed", extra={"attempt": attempt, "error": type(exc).__name__})
    raise ConnectionError(f"database ping failed after {retries + 1} attempts") from last_error
