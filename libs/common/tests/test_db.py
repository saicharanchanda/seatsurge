"""db.ping: per-attempt timeout and one retry, with a stand-in for the SQLAlchemy engine."""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from seatsurge_common.db import ping
from seatsurge_common.settings import ServiceSettings


class FakeEngine:
    """Each connect() follows the next scripted behaviour: "ok", "hang" or "error"."""

    def __init__(self, *behaviours: str) -> None:
        self.behaviours = list(behaviours)
        self.attempts = 0

    @asynccontextmanager
    async def connect(self) -> AsyncIterator[Any]:
        self.attempts += 1
        behaviour = self.behaviours.pop(0)
        if behaviour == "hang":
            await asyncio.sleep(10)
        if behaviour == "error":
            raise ConnectionRefusedError("connection refused")
        yield self

    async def execute(self, _statement: object) -> None:
        return None


async def test_healthy_db_needs_one_attempt() -> None:
    engine = FakeEngine("ok")
    await ping(engine, timeout_s=0.2)  # type: ignore[arg-type]
    assert engine.attempts == 1


async def test_slow_first_connection_is_retried() -> None:
    engine = FakeEngine("hang", "ok")

    start = time.perf_counter()
    await ping(engine, timeout_s=0.2, retries=1)  # type: ignore[arg-type]

    assert engine.attempts == 2
    assert time.perf_counter() - start < 1  # the hang was cut at the attempt timeout, not waited out


async def test_failed_first_connection_is_retried() -> None:
    engine = FakeEngine("error", "ok")
    await ping(engine, timeout_s=0.2, retries=1)  # type: ignore[arg-type]
    assert engine.attempts == 2


async def test_gives_up_after_retries() -> None:
    engine = FakeEngine("hang", "error")

    with pytest.raises(ConnectionError, match="after 2 attempts"):
        await ping(engine, timeout_s=0.2, retries=1)  # type: ignore[arg-type]

    assert engine.attempts == 2


def test_readiness_budget_fits_all_attempts() -> None:
    """The outer /readyz timeout must leave room for every DB attempt, or the retry never happens."""
    s = ServiceSettings(service_name="s", db_user="u", db_password="p")
    assert s.readiness_timeout_s > s.readiness_db_attempt_timeout_s * (s.readiness_db_retries + 1)
