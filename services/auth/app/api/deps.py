"""FastAPI dependencies. Tests swap these via ``app.dependency_overrides``."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.health import Check
from app.services.passwords import Passwords
from app.services.ratelimit import RateLimiter
from app.services.sessions import SessionWriter
from app.settings import Settings, get_settings
from seatsurge_common import db, redis
from seatsurge_common.db import session_scope


def settings_dep() -> Settings:
    return get_settings()


async def db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in session_scope(request.app.state.session_factory):
        yield session


def passwords_dep(request: Request) -> Passwords:
    passwords: Passwords = request.app.state.passwords
    return passwords


def session_writer_dep(request: Request) -> SessionWriter:
    writer: SessionWriter = request.app.state.session_writer
    return writer


def rate_limiter_dep(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


def client_ip(request: Request) -> str:
    # Uvicorn runs with --proxy-headers, so behind Traefik this is the real client from X-Forwarded-For.
    return request.client.host if request.client else "unknown"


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
PasswordsDep = Annotated[Passwords, Depends(passwords_dep)]
SessionWriterDep = Annotated[SessionWriter, Depends(session_writer_dep)]
RateLimiterDep = Annotated[RateLimiter, Depends(rate_limiter_dep)]
ClientIp = Annotated[str, Depends(client_ip)]
