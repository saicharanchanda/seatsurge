"""Readiness logic. No FastAPI imports: business logic stays testable without HTTP."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

from app.schemas.health import CheckStatus, ReadinessResponse

logger = logging.getLogger(__name__)

Check = Callable[[], Awaitable[None]]


async def _run(name: str, check: Check, timeout_s: float) -> CheckStatus:
    try:
        await asyncio.wait_for(check(), timeout=timeout_s)
    except TimeoutError:
        logger.warning("readiness_check_timeout", extra={"check": name, "timeout_s": timeout_s})
        return "timeout"
    except Exception as exc:  # any failure means "not ready"; details go to logs, not the response
        logger.warning("readiness_check_failed", extra={"check": name, "error": type(exc).__name__})
        return "error"
    return "ok"


async def check_readiness(checks: Mapping[str, Check], timeout_s: float) -> ReadinessResponse:
    """Run all dependency checks concurrently; ready only if every one succeeds in time."""
    names = list(checks)
    results = await asyncio.gather(*(_run(n, checks[n], timeout_s) for n in names))
    statuses = dict(zip(names, results, strict=True))
    ready = all(s == "ok" for s in statuses.values())
    return ReadinessResponse(status="ready" if ready else "not_ready", checks=statuses)
