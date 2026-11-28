"""FastAPI dependencies. Tests swap these via ``app.dependency_overrides``."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.cache import CatalogCache
from app.services.health import Check
from app.settings import Settings, get_settings
from seatsurge_common import db, redis
from seatsurge_common.db import session_scope


def settings_dep() -> Settings:
    return get_settings()


async def db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in session_scope(request.app.state.session_factory):
        yield session


def cache_dep(request: Request) -> CatalogCache:
    cache: CatalogCache = request.app.state.cache
    return cache


def readiness_checks(request: Request) -> dict[str, Check]:
    state = request.app.state
    settings: Settings = state.settings
    return {
        "postgres": partial(
            db.ping,
            state.db_engine,
            timeout_s=settings.readiness_db_attempt_timeout_s,
            retries=settings.readiness_db_retries,
        ),
        "redis": partial(redis.ping, state.redis_sessions),
    }


SettingsDep = Annotated[Settings, Depends(settings_dep)]
DbSession = Annotated[AsyncSession, Depends(db_session)]
CacheDep = Annotated[CatalogCache, Depends(cache_dep)]
