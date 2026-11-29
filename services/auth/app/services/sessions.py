"""Session writes. Per ADR-0003 the auth service is the ONLY writer; other services just read.

Besides ``sess:<sha256(sid)>`` each user has an index ``user_sess:<user_id>``: the set of their session
keys, so "log out everywhere" can delete every session of one user without scanning Redis.
"""

import uuid
from datetime import UTC, datetime

from pydantic import ValidationError
from redis.asyncio import Redis

from seatsurge_common.sessions import (
    Role,
    SessionData,
    is_well_formed_sid,
    new_csrf_token,
    new_session_id,
    session_key,
)

USER_SESSIONS_PREFIX = "user_sess:"


def user_sessions_key(user_id: uuid.UUID) -> str:
    return f"{USER_SESSIONS_PREFIX}{user_id}"


class SessionWriter:
    def __init__(self, redis: Redis, idle_ttl_s: int, absolute_ttl_s: int) -> None:
        self._redis = redis
        self._idle_ttl_s = idle_ttl_s
        self._absolute_ttl_s = absolute_ttl_s

    async def create(self, user_id: uuid.UUID, role: Role) -> tuple[str, SessionData]:
        """New random id + CSRF token. Returns the raw id (for the cookie) and the stored record."""
        sid = new_session_id()
        session = SessionData(user_id=user_id, role=role, csrf=new_csrf_token(), created_at=datetime.now(UTC))
        key = session_key(sid)
        # NX: never overwrite an existing key (a 256-bit collision won't happen, but it costs nothing).
        created = await self._redis.set(key, session.model_dump_json(), ex=self._idle_ttl_s, nx=True)
        if not created:
            raise RuntimeError("session id collision")
        index = user_sessions_key(user_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            # The index lives as long as the longest possible session; members that expired on their own
            # are harmless (deleting a missing key is a no-op) and go when the index expires.
            pipe.sadd(index, key)
            pipe.expire(index, self._absolute_ttl_s)
            await pipe.execute()
        return sid, session

    async def delete(self, sid: str) -> None:
        if not is_well_formed_sid(sid):
            return
        key = session_key(sid)
        raw = await self._redis.getdel(key)
        if raw is None:
            return
        try:
            user_id = SessionData.model_validate_json(raw).user_id
        except ValidationError:
            return  # unknown format: the session itself is gone, which is what matters
        await self._redis.srem(user_sessions_key(user_id), key)

    async def revoke_all(self, user_id: uuid.UUID) -> int:
        """Delete every session of a user ("log out everywhere"). Returns how many were live."""
        index = user_sessions_key(user_id)
        keys = [str(k) for k in await self._redis.smembers(index)]
        live = int(await self._redis.delete(*keys)) if keys else 0
        await self._redis.delete(index)
        return live
