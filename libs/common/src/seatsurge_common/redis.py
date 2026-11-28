"""Async Redis client factory.

Logical DBs by purpose (see docs/architecture.md): 0 sessions · 1 cache · 2 seat locks · 3 rate limits.
A service that needs more than one passes ``db=`` explicitly.
"""

from __future__ import annotations

from redis.asyncio import Redis

from seatsurge_common.settings import ServiceSettings


def create_redis(settings: ServiceSettings, db: int | None = None) -> Redis:
    """Create a pooled client. Short timeouts so a slow Redis fails fast instead of piling up requests."""
    password = settings.redis_password.get_secret_value() if settings.redis_password else None
    return Redis(
        host=settings.redis_host,
        port=settings.redis_port,
        db=settings.redis_db if db is None else db,
        password=password,
        decode_responses=True,
        socket_timeout=settings.redis_timeout_s,
        socket_connect_timeout=settings.redis_timeout_s,
        health_check_interval=30,
        client_name=settings.service_name,
    )


async def ping(client: Redis) -> None:
    """Raise if Redis is unreachable. Used by ``/readyz``."""
    if not await client.ping():
        raise ConnectionError("Redis PING did not return PONG")
