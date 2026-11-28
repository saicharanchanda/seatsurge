"""Seat holds in Redis db2 (ADR-0005). No FastAPI imports.

Keys (all expire with the hold's TTL):
    seat:<show>:<seat>        → hold_id      the lock itself, SET NX PX semantics via Lua
    hold:<hold_id>            → JSON record  who holds what, until when
    userhold:<show>:<user>    → hold_id      at most one active hold per user per show
    held:<show>               → sorted set   seat ids scored by expiry (ms), for the availability view

Acquire and release are Lua scripts, so each runs atomically: a hold takes all of its seats or none.
"""

from __future__ import annotations

import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

# KEYS: 1 userhold, 2 hold record, 3 held zset, 4.. seat keys
# ARGV: 1 hold_id, 2 ttl_ms, 3 record json, 4 expiry epoch ms, 5.. seat ids (same order as the seat keys)
_ACQUIRE = """
local existing = redis.call('GET', KEYS[1])
if existing then
  return {'user_has_hold', existing}
end
local taken = {}
for i = 4, #KEYS do
  if redis.call('EXISTS', KEYS[i]) == 1 then
    table.insert(taken, ARGV[i + 1])
  end
end
if #taken > 0 then
  return {'taken', unpack(taken)}
end
for i = 4, #KEYS do
  redis.call('SET', KEYS[i], ARGV[1], 'PX', ARGV[2])
  redis.call('ZADD', KEYS[3], ARGV[4], ARGV[i + 1])
end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
redis.call('SET', KEYS[2], ARGV[3], 'PX', ARGV[2])
if redis.call('PTTL', KEYS[3]) < tonumber(ARGV[2]) then
  redis.call('PEXPIRE', KEYS[3], ARGV[2])
end
return {'ok'}
"""

# KEYS: 1 userhold, 2 hold record, 3 held zset, 4.. seat keys;  ARGV: 1 hold_id, 2.. seat ids
# Compare-and-delete: a seat key is removed only while it still belongs to this hold.
_RELEASE = """
local released = 0
for i = 4, #KEYS do
  if redis.call('GET', KEYS[i]) == ARGV[1] then
    redis.call('DEL', KEYS[i])
    redis.call('ZREM', KEYS[3], ARGV[i - 2])
    released = released + 1
  end
end
if redis.call('GET', KEYS[1]) == ARGV[1] then
  redis.call('DEL', KEYS[1])
end
redis.call('DEL', KEYS[2])
return released
"""


def seat_key(show_id: uuid.UUID, seat_id: uuid.UUID) -> str:
    return f"seat:{show_id}:{seat_id}"


def hold_key(hold_id: str) -> str:
    return f"hold:{hold_id}"


def user_hold_key(show_id: uuid.UUID, user_id: uuid.UUID) -> str:
    return f"userhold:{show_id}:{user_id}"


def held_key(show_id: uuid.UUID) -> str:
    return f"held:{show_id}"


def new_hold_id() -> str:
    return secrets.token_urlsafe(16)


@dataclass(frozen=True)
class Hold:
    hold_id: str
    user_id: uuid.UUID
    show_id: uuid.UUID
    seat_ids: tuple[uuid.UUID, ...]
    expires_at: datetime

    def to_json(self) -> str:
        return json.dumps(
            {
                "hold_id": self.hold_id,
                "user_id": str(self.user_id),
                "show_id": str(self.show_id),
                "seat_ids": [str(s) for s in self.seat_ids],
                "expires_at": self.expires_at.isoformat(),
            }
        )

    @classmethod
    def from_json(cls, raw: str) -> Hold:
        data = json.loads(raw)
        return cls(
            hold_id=data["hold_id"],
            user_id=uuid.UUID(data["user_id"]),
            show_id=uuid.UUID(data["show_id"]),
            seat_ids=tuple(uuid.UUID(s) for s in data["seat_ids"]),
            expires_at=datetime.fromisoformat(data["expires_at"]),
        )


@dataclass(frozen=True)
class AcquireResult:
    hold: Hold | None = None
    taken: tuple[uuid.UUID, ...] = ()  # seats someone else holds
    existing_hold_id: str | None = None  # the user's active hold for this show


class HoldStore:
    def __init__(self, redis: Redis, ttl_s: int) -> None:
        self.redis = redis
        self.ttl_ms = ttl_s * 1000
        self._acquire = redis.register_script(_ACQUIRE)
        self._release = redis.register_script(_RELEASE)

    async def acquire(
        self, user_id: uuid.UUID, show_id: uuid.UUID, seat_ids: list[uuid.UUID]
    ) -> AcquireResult:
        now_ms = int(time.time() * 1000)
        expiry_ms = now_ms + self.ttl_ms
        hold = Hold(
            hold_id=new_hold_id(),
            user_id=user_id,
            show_id=show_id,
            seat_ids=tuple(seat_ids),
            expires_at=datetime.fromtimestamp(expiry_ms / 1000, UTC),
        )
        keys = [user_hold_key(show_id, user_id), hold_key(hold.hold_id), held_key(show_id)]
        keys += [seat_key(show_id, s) for s in seat_ids]
        args: list[str | int] = [hold.hold_id, self.ttl_ms, hold.to_json(), expiry_ms]
        args += [str(s) for s in seat_ids]
        result = [str(x) for x in await self._acquire(keys=keys, args=args)]
        if result[0] == "ok":
            return AcquireResult(hold=hold)
        if result[0] == "user_has_hold":
            return AcquireResult(existing_hold_id=result[1])
        return AcquireResult(taken=tuple(uuid.UUID(s) for s in result[1:]))

    async def get(self, hold_id: str) -> Hold | None:
        raw = await self.redis.get(hold_key(hold_id))
        return Hold.from_json(str(raw)) if raw is not None else None

    async def owns_all_seats(self, hold: Hold) -> bool:
        """True if every seat lock still belongs to this hold (none expired or taken over)."""
        values = await self.redis.mget([seat_key(hold.show_id, s) for s in hold.seat_ids])
        return all(v == hold.hold_id for v in values)

    async def release(self, hold: Hold) -> int:
        keys = [user_hold_key(hold.show_id, hold.user_id), hold_key(hold.hold_id), held_key(hold.show_id)]
        keys += [seat_key(hold.show_id, s) for s in hold.seat_ids]
        args = [hold.hold_id, *(str(s) for s in hold.seat_ids)]
        return int(await self._release(keys=keys, args=args))

    async def release_quietly(self, hold: Hold) -> None:
        """Release after a successful DB commit. If Redis fails here, the locks expire with their TTL."""
        try:
            await self.release(hold)
        except RedisError as exc:
            logger.warning(
                "hold_release_failed", extra={"hold_id": hold.hold_id, "error": type(exc).__name__}
            )

    async def held_seats(self, show_id: uuid.UUID) -> list[uuid.UUID]:
        """Seat ids currently held for a show. Trims members whose hold has expired."""
        now_ms = int(time.time() * 1000)
        key = held_key(show_id)
        async with self.redis.pipeline(transaction=False) as pipe:
            pipe.zremrangebyscore(key, "-inf", now_ms)
            pipe.zrangebyscore(key, now_ms, "+inf")
            _, members = await pipe.execute()
        return [uuid.UUID(str(m)) for m in members]
