"""Cache-aside for catalog reads (Redis db1). No FastAPI imports.

- Event lists: the key includes a *generation* number. Any admin write that can change a list bumps
  the generation (one INCR), so every cached list, for every filter combination, is invalid at once.
  Old keys are never read again and expire on their TTL.
- Show detail: one key per show, deleted explicitly when that show (or its event) changes.
- Redis is an optimisation, not a dependency: if it fails, reads go to Postgres and the error is
  counted. A catalog page must never fail because the cache is down.
"""

import hashlib
import json
import logging
import uuid
from collections.abc import Iterable, Mapping

from redis.asyncio import Redis
from redis.exceptions import RedisError

from seatsurge_common.metrics import CACHE_ERRORS, CACHE_HITS, CACHE_MISSES

logger = logging.getLogger(__name__)

PREFIX = "catalog:v1"
EVENTS_GENERATION_KEY = f"{PREFIX}:events:gen"


def _show_key(show_id: uuid.UUID) -> str:
    return f"{PREFIX}:show:{show_id}"


def _list_key(generation: str, params: Mapping[str, object]) -> str:
    canonical = json.dumps(params, sort_keys=True, default=str, separators=(",", ":"))
    return f"{PREFIX}:events:{generation}:{hashlib.sha256(canonical.encode()).hexdigest()[:32]}"


class CatalogCache:
    def __init__(self, redis: Redis, event_list_ttl_s: int, show_ttl_s: int) -> None:
        self._redis = redis
        self._list_ttl = event_list_ttl_s
        self._show_ttl = show_ttl_s

    # --- event lists ---------------------------------------------------------------

    async def get_event_list(self, params: Mapping[str, object]) -> tuple[str | None, str | None]:
        """Returns (cached JSON or None, key to store under on a miss, or None if Redis is down)."""
        try:
            generation = await self._redis.get(EVENTS_GENERATION_KEY) or "0"
            key = _list_key(str(generation), params)
            raw = await self._redis.get(key)
        except RedisError:
            self._failed("get_event_list")
            CACHE_MISSES.labels("event_list").inc()
            return None, None
        value = None if raw is None else str(raw)  # decode_responses=True: already str
        (CACHE_HITS if value is not None else CACHE_MISSES).labels("event_list").inc()
        return value, key

    async def set_event_list(self, key: str, payload: str) -> None:
        # Written under the generation read before the DB query: if an admin write bumped it meanwhile,
        # this entry is simply never read (readers use the new generation). No stale data is served.
        await self._safe_set(key, payload, self._list_ttl, "set_event_list")

    async def invalidate_event_lists(self) -> None:
        try:
            await self._redis.incr(EVENTS_GENERATION_KEY)
        except RedisError:
            self._failed("invalidate_event_lists")

    # --- show detail -----------------------------------------------------------------

    async def get_show(self, show_id: uuid.UUID) -> str | None:
        try:
            raw = await self._redis.get(_show_key(show_id))
        except RedisError:
            self._failed("get_show")
            raw = None
        value = None if raw is None else str(raw)
        (CACHE_HITS if value is not None else CACHE_MISSES).labels("show").inc()
        return value

    async def set_show(self, show_id: uuid.UUID, payload: str) -> None:
        await self._safe_set(_show_key(show_id), payload, self._show_ttl, "set_show")

    async def invalidate_shows(self, show_ids: Iterable[uuid.UUID]) -> None:
        keys = [_show_key(s) for s in show_ids]
        if not keys:
            return
        try:
            await self._redis.delete(*keys)
        except RedisError:
            self._failed("invalidate_shows")

    # --- helpers -----------------------------------------------------------------------

    async def _safe_set(self, key: str, payload: str, ttl: int, op: str) -> None:
        try:
            await self._redis.set(key, payload, ex=ttl)
        except RedisError:
            self._failed(op)

    @staticmethod
    def _failed(op: str) -> None:
        CACHE_ERRORS.labels(op).inc()
        logger.warning("cache_unavailable", extra={"op": op})
