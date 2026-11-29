"""Black-box tests through Traefik at /api/auth (run `make up` first)."""

import os
import uuid
from collections.abc import Iterator

import httpx
import pytest

from tests.conftest import PASSWORD

pytestmark = pytest.mark.integration

BASE_URL = os.environ.get("AUTH_BASE_URL", "http://localhost:8080/api/auth")


@pytest.fixture(scope="module")
def client() -> Iterator[httpx.Client]:
    with httpx.Client(base_url=BASE_URL, timeout=10) as c:
        try:
            c.get("/healthz")
        except httpx.TransportError as exc:
            pytest.fail(f"Stack not reachable at {BASE_URL} ({exc}). Run `make up` first.")
        yield c


def test_health_through_proxy(client: httpx.Client) -> None:
    assert client.get("/healthz").status_code == 200
    # Readiness, metrics and API docs are internal: not routed by Traefik (Phase 7 hardening).
    for path in ("/readyz", "/metrics", "/docs", "/openapi.json"):
        assert client.get(path).status_code == 404, path


def test_full_flow_through_proxy(client: httpx.Client) -> None:
    email = f"stack-{uuid.uuid4().hex[:12]}@example.com"
    assert client.post("/signup", json={"email": email, "password": PASSWORD}).status_code == 201

    login = client.post("/login", json={"email": email, "password": PASSWORD})
    assert login.status_code == 200, login.text
    set_cookie = login.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert "Path=/" in set_cookie
    sid = login.cookies["sid"]
    csrf = login.json()["csrf_token"]
    # httpx (like browsers off localhost) won't send a Secure cookie over plain http, so send it by hand.
    cookie = {"Cookie": f"sid={sid}"}

    assert client.get("/me", headers=cookie).status_code == 200
    assert client.post("/logout", headers=cookie | {"X-CSRF-Token": csrf}).status_code == 204
    assert client.get("/me", headers=cookie).status_code == 401


def test_proxy_security_headers(client: httpx.Client) -> None:
    headers = client.get("/healthz").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "DENY"
