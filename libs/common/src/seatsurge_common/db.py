"""Async SQLAlchemy engine and session factory.

One engine (= one connection pool) per process, created at start-up and disposed on shutdown.
Sessions are short-lived: one per request or unit of work.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from seatsurge_common.settings import ServiceSettings


def create_engine(settings: ServiceSettings) -> AsyncEngine:
    """Create the pooled engine. Pool size comes from env so it can be tuned per replica count."""
    return create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_timeout=settings.db_pool_timeout_s,
        pool_pre_ping=True,  # drop dead connections after a Postgres restart instead of failing a request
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


async def ping(engine: AsyncEngine) -> None:
    """Raise if Postgres is unreachable. Used by ``/readyz``."""
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
