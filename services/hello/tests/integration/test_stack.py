"""Black-box tests against the running Compose stack, through Traefik (run `make up` first).

They prove what unit tests can't: routing, prefix stripping, real Postgres/Redis connectivity with
the hello_svc role, and the proxy's security headers.
"""

import os
from collections.abc import Iterator

import httpx
import pytest

pytestmark = pytest.mark.integration

BASE_URL = os.environ.get("HELLO_BASE_URL", "http://localhost:8080/api/hello")


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=BASE_URL, timeout=5) as c:
        try:
            c.get("/healthz")
        except httpx.TransportError as exc:
            pytest.fail(f"Stack not reachable at {BASE_URL} ({exc}). Run `make up` first.")
        yield c


def test_liveness_through_proxy(client: httpx.Client) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200


def test_readiness_reaches_real_postgres_and_redis(client: httpx.Client) -> None:
    response = client.get("/readyz")

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


def test_request_id_round_trips_through_proxy(client: httpx.Client) -> None:
    response = client.get("/", headers={"X-Request-ID": "integration-check"})
    assert response.headers["x-request-id"] == "integration-check"


def test_proxy_adds_security_headers(client: httpx.Client) -> None:
    headers = client.get("/").headers

    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in headers["content-security-policy"]


def test_openapi_uses_proxy_prefix(client: httpx.Client) -> None:
    spec = client.get("/openapi.json").json()
    assert spec["servers"] == [{"url": "/api/hello"}]
