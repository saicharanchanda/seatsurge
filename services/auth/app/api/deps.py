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
from seatsurge_common.errors import ForbiddenError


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
    # Uvicorn runs with --proxy-headers and trusts X-Forwarded-For only from FORWARDED_ALLOW_IPS (Traefik's
    # address in Compose), so this is the real client and a client can't spoof it.
    return request.client.host if request.client else "unknown"


def require_allowed_origin(request: Request, settings: Annotated[Settings, Depends(settings_dep)]) -> None:
    """Second layer against login CSRF on the endpoints that set the session cookie.

    SameSite=Lax already keeps cross-site POSTs from carrying cookies, but login and signup need no cookie
    to do harm (an attacker could log a victim into the attacker's account). Browsers always send
    `Origin` on cross-origin POSTs, so a request with a foreign Origin is refused. Requests without an
    Origin header (curl, server-to-server) are allowed: they aren't driven by a victim's browser.
    """
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.allowed_origin_set:
        raise ForbiddenError("Requests from this origin are not allowed", code="origin_not_allowed")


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
