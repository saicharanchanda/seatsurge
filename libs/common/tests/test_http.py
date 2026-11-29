"""Request-id middleware + error handlers, exercised through a tiny FastAPI app."""

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
import sqlalchemy.exc
from fastapi import FastAPI
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError

from seatsurge_common.errors import ConflictError, install_error_handlers
from seatsurge_common.logging import request_id_ctx
from seatsurge_common.middleware import RequestContextMiddleware


class Login(BaseModel):
    email: str
    password: str


def build_app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/ok")
    async def ok() -> dict[str, str | None]:
        return {"request_id": request_id_ctx.get()}

    @app.get("/conflict")
    async def conflict() -> None:
        raise ConflictError("Seat already held", code="seat_held")

    @app.post("/login")
    async def login(body: Login) -> None:
        return None

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    @app.get("/redis-down")
    async def redis_down() -> None:
        raise RedisConnectionError("Error 111 connecting to redis:6379. Connection refused.")

    @app.get("/postgres-down")
    async def postgres_down() -> None:
        raise sqlalchemy.exc.OperationalError("SELECT 1", {}, ConnectionRefusedError("refused"))

    return app


@pytest.mark.parametrize("path", ["/redis-down", "/postgres-down"])
async def test_dependency_outage_is_503_with_retry_after(client: httpx.AsyncClient, path: str) -> None:
    response = await client.get(path)

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    body = response.json()["error"]
    assert body["code"] == "dependency_unavailable"
    assert "redis" not in body["message"].lower()
    assert "refused" not in body["message"].lower()


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=build_app())
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


async def test_generates_request_id_and_exposes_it(client: httpx.AsyncClient) -> None:
    response = await client.get("/ok")

    request_id = response.headers["x-request-id"]
    assert len(request_id) == 32
    assert response.json() == {"request_id": request_id}


async def test_keeps_valid_incoming_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/ok", headers={"X-Request-ID": "abc-123"})
    assert response.headers["x-request-id"] == "abc-123"


async def test_replaces_unsafe_incoming_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/ok", headers={"X-Request-ID": "bad id\twith spaces"})
    assert response.headers["x-request-id"] != "bad id\twith spaces"


async def test_app_error_uses_standard_shape(client: httpx.AsyncClient) -> None:
    response = await client.get("/conflict")

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "seat_held"
    assert error["message"] == "Seat already held"
    assert error["request_id"] == response.headers["x-request-id"]


async def test_unknown_route_uses_standard_shape(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_validation_error_never_echoes_input(client: httpx.AsyncClient) -> None:
    response = await client.post("/login", json={"password": "hunter2"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"][0]["field"] == "body.email"
    assert "hunter2" not in response.text


async def test_unhandled_error_is_generic_500_with_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/boom")

    assert response.status_code == 500
    error = response.json()["error"]
    assert error["code"] == "internal_error"
    assert "secret internals" not in response.text
    assert error["request_id"] == response.headers["x-request-id"]


async def test_request_deadline_turns_a_hang_into_503() -> None:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware, deadline_s=0.1)

    @app.get("/hang")
    async def hang() -> None:
        await asyncio.sleep(5)  # a dependency that never answers

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/hang")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "deadline_exceeded"
    assert response.headers["retry-after"] == "5"
    assert response.headers["x-request-id"]


class _PgError(Exception):
    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"sqlstate {sqlstate}")
        self.sqlstate = sqlstate


@pytest.mark.parametrize(
    ("sqlstate", "status"),
    [
        ("57P03", 503),  # cannot connect now: Postgres restarting (seen in the drill)
        ("57P01", 503),  # admin shutdown
        ("08006", 503),  # connection failure
        ("42601", 500),  # syntax error: a bug, not an outage
        ("23505", 500),  # unique violation that nobody handled: a bug
    ],
)
async def test_database_errors_are_classified(sqlstate: str, status: int) -> None:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/db")
    async def db() -> None:
        raise sqlalchemy.exc.DBAPIError("SELECT 1", {}, _PgError(sqlstate))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/db")

    assert response.status_code == status
