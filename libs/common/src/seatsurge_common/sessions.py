"""Server-side sessions, shared by every service (ADR-0003).

- The browser holds only an opaque, random session id in the ``sid`` cookie.
- Redis db0 holds ``sess:<sha256(sid)>`` → JSON :class:`SessionData`. The raw id is never stored,
  so reading Redis does not reveal anyone's cookie.
- ``auth`` is the only writer (create / rotate / delete). Other services only read and slide the TTL.
- The idle TTL slides on every authenticated request, capped by an absolute lifetime from login.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ValidationError
from redis.asyncio import Redis

logger = logging.getLogger(__name__)

SESSION_COOKIE = "sid"
CSRF_HEADER = "X-CSRF-Token"
SESSION_KEY_PREFIX = "sess:"
SESSION_VERSION: Final = 1
Role = Literal["user", "admin"]

# token_urlsafe(32) → 43 chars of [A-Za-z0-9_-]. Reject anything else before touching Redis.
_SID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$")


class SessionData(BaseModel):
    """What a session record contains. Versioned: readers treat unknown versions as logged out."""

    v: Literal[1] = 1  # == SESSION_VERSION
    user_id: UUID
    role: Role
    csrf: str
    created_at: datetime


def new_session_id() -> str:
    """256 bits from the OS CSPRNG."""
    return secrets.token_urlsafe(32)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def is_well_formed_sid(sid: str) -> bool:
    return bool(_SID_PATTERN.match(sid))


def session_key(sid: str) -> str:
    return SESSION_KEY_PREFIX + hashlib.sha256(sid.encode()).hexdigest()


def csrf_matches(expected: str, provided: str | None) -> bool:
    """Constant-time comparison so the token can't be guessed byte by byte from response timing."""
    return provided is not None and hmac.compare_digest(expected.encode(), provided.encode())


class SessionReader:
    """Read a session and slide its TTL. Never creates or deletes (auth does that)."""

    def __init__(self, redis: Redis, idle_ttl_s: int, absolute_ttl_s: int) -> None:
        self._redis = redis
        self._idle_ttl_s = idle_ttl_s
        self._absolute_ttl_s = absolute_ttl_s

    async def read(self, sid: str) -> SessionData | None:
        if not is_well_formed_sid(sid):
            return None
        key = session_key(sid)
        # GETEX reads and refreshes the idle TTL in one round trip.
        raw = await self._redis.getex(key, ex=self._idle_ttl_s)
        if raw is None:
            return None
        try:
            session = SessionData.model_validate_json(raw)
        except ValidationError:
            logger.warning("session_unreadable")  # unknown version or corrupt: treat as logged out
            return None

        remaining = self._absolute_ttl_s - (datetime.now(UTC) - session.created_at).total_seconds()
        if remaining <= 0:
            return None
        if remaining < self._idle_ttl_s:
            # Near the absolute cap: don't let the sliding TTL outlive it.
            await self._redis.expire(key, timedelta(seconds=int(remaining) + 1))
        return session
