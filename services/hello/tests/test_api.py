import asyncio

import httpx

from app.services.health import Check
from tests.conftest import fail


async def test_healthz_is_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_healthz_does_not_depend_on_dependencies(
    client: httpx.AsyncClient, checks: dict[str, Check]
) -> None:
    checks["postgres"] = fail

    response = await client.get("/healthz")

    assert response.status_code == 200


async def test_readyz_ready_when_all_checks_pass(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


async def test_readyz_503_when_a_dependency_fails(
    client: httpx.AsyncClient, checks: dict[str, Check]
) -> None:
    checks["postgres"] = fail

    response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "checks": {"postgres": "error", "redis": "ok"}}
    assert "5432" not in response.text  # failure details go to logs, not to clients


async def test_readyz_503_when_a_dependency_hangs(
    client: httpx.AsyncClient, checks: dict[str, Check]
) -> None:
    async def hang() -> None:
        await asyncio.sleep(10)

    checks["redis"] = hang

    response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json()["checks"]["redis"] == "timeout"


async def test_greeting(client: httpx.AsyncClient) -> None:
    response = await client.get("/")

    assert response.status_code == 200
    assert response.json() == {"service": "hello", "message": "Hello from hello"}


async def test_every_response_has_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/", headers={"X-Request-ID": "trace-me"})
    assert response.headers["x-request-id"] == "trace-me"


async def test_unknown_route_returns_standard_error(client: httpx.AsyncClient) -> None:
    response = await client.get("/does-not-exist")

    assert response.status_code == 404
    body = response.json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["request_id"] == response.headers["x-request-id"]
