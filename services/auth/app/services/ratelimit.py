"""Fixed-window rate limiter in Redis (db3).

One counter per (scope, subject, window). INCR is atomic, so the limit holds across any number of
replicas. Fixed windows allow a burst of up to 2x at a window edge; that is acceptable here because
account lockout is the real brute-force defence and this mainly caps hashing cost.
"""

import hashlib
import time

from redis.asyncio import Redis


class RateLimiter:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def hit(self, scope: str, subject: str, limit: int, window_s: int) -> int | None:
        """Count one attempt. Return None if allowed, or the seconds until the window resets."""
        now = int(time.time())
        window_start = now - now % window_s
        # Hash the subject: keys never contain raw emails or IPs.
        digest = hashlib.sha256(subject.encode()).hexdigest()[:32]
        key = f"rl:{scope}:{digest}:{window_start}"

        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window_s, nx=True)
            count, _ = await pipe.execute()

        if int(count) > limit:
            return window_start + window_s - now
        return None
