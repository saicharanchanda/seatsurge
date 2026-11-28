"""FastAPI dependencies for authentication and authorisation (ADR-0003).

Usage in any service::

    @router.get("/bookings/mine")
    async def mine(session: CurrentSession) -> ...: ...

    @router.post("/admin/shows", dependencies=[Depends(require_role("admin"))])
    async def create_show(...) -> ...: ...

The app must set ``app.state.session_reader`` (a :class:`SessionReader`) at start-up.
CSRF is enforced here for every unsafe method, so no route can forget it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request

from seatsurge_common.errors import ForbiddenError, UnauthorizedError
from seatsurge_common.sessions import (
    CSRF_HEADER,
    SESSION_COOKIE,
    Role,
    SessionData,
    SessionReader,
    csrf_matches,
)

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


async def current_session(request: Request) -> SessionData:
    """The caller's session, or 401. On POST/PUT/PATCH/DELETE also requires a matching CSRF token (403)."""
    sid = request.cookies.get(SESSION_COOKIE)
    if not sid:
        raise UnauthorizedError("Authentication required")
    reader: SessionReader = request.app.state.session_reader
    session = await reader.read(sid)
    if session is None:
        raise UnauthorizedError("Authentication required")
    if request.method not in SAFE_METHODS and not csrf_matches(
        session.csrf, request.headers.get(CSRF_HEADER)
    ):
        raise ForbiddenError("Missing or invalid CSRF token", code="csrf_failed")
    return session


CurrentSession = Annotated[SessionData, Depends(current_session)]


def require_role(*roles: Role) -> Callable[[SessionData], Awaitable[SessionData]]:
    """Dependency factory: 401 if not logged in, 403 if logged in without one of ``roles``."""
    allowed = frozenset(roles)

    async def dependency(session: CurrentSession) -> SessionData:
        if session.role not in allowed:
            raise ForbiddenError("You do not have permission to do this")
        return session

    return dependency
