"""Readiness logic without HTTP."""

import asyncio
import time

from app.services.health import check_readiness
from tests.conftest import fail, ok


async def test_ready_when_no_failures() -> None:
    report = await check_readiness({"a": ok, "b": ok}, timeout_s=1)
    assert report.status == "ready"


async def test_not_ready_when_any_check_fails() -> None:
    report = await check_readiness({"a": ok, "b": fail}, timeout_s=1)
    assert report.status == "not_ready"
    assert report.checks == {"a": "ok", "b": "error"}


async def test_checks_run_concurrently() -> None:
    async def slow() -> None:
        await asyncio.sleep(0.2)

    start = time.perf_counter()
    await check_readiness({"a": slow, "b": slow, "c": slow}, timeout_s=1)

    assert time.perf_counter() - start < 0.5  # 3 x 0.2s would be 0.6s if sequential
