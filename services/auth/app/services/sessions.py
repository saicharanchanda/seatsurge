"""Session writes. Per ADR-0003 the auth service is the ONLY writer; other services just read."""

import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis

from seatsurge_common.sessions import (
    Role,
    SessionData,
    is_well_formed_sid,
    new_csrf_token,
    new_session_id,
    session_key,
)


class SessionWriter:
    def __init__(self, redis: Redis, idle_ttl_s: int) -> None:
        self._redis = redis
        self._idle_ttl_s = idle_ttl_s

    async def create(self, user_id: uuid.UUID, role: Role) -> tuple[str, SessionData]:
        """New random id + CSRF token. Returns the raw id (for the cookie) and the stored record."""
        sid = new_session_id()
        session = SessionData(user_id=user_id, role=role, csrf=new_csrf_token(), created_at=datetime.now(UTC))
        # NX: never overwrite an existing key (a 256-bit collision won't happen, but it costs nothing).
        created = await self._redis.set(
            session_key(sid), session.model_dump_json(), ex=self._idle_ttl_s, nx=True
        )
        if not created:
            raise RuntimeError("session id collision")
        return sid, session

    async def delete(self, sid: str) -> None:
        if is_well_formed_sid(sid):
            await self._redis.delete(session_key(sid))
