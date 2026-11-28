"""Session reader + auth dependencies, with an in-memory stand-in for Redis."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import Depends, FastAPI

from seatsurge_common.auth import CurrentSession, require_role
from seatsurge_common.errors import install_error_handlers
from seatsurge_common.middleware import RequestContextMiddleware
from seatsurge_common.sessions import (
    SessionData,
    SessionReader,
    csrf_matches,
    new_session_id,
    session_key,
)

IDLE = 3600
ABSOLUTE = 7 * 24 * 3600


class FakeRedis:
    """Implements just the two calls SessionReader makes."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttl: dict[str, int] = {}

    async def getex(self, key: str, ex: int) -> str | None:
        if key in self.data:
            self.ttl[key] = ex
        return self.data.get(key)

    async def expire(self, key: str, time: timedelta) -> bool:
        self.ttl[key] = int(time.total_seconds())
        return True


def store(
    redis: FakeRedis, role: str = "user", age: timedelta = timedelta(0), **extra: object
) -> tuple[str, str]:
    sid = new_session_id()
    session = SessionData(
        user_id=uuid.uuid4(),
        role=role,
        csrf="csrf-" + sid[:8],
        created_at=datetime.now(UTC) - age,
    )
    # Raw JSON, so tests can also store records a reader must reject (e.g. an unknown version).
    redis.data[session_key(sid)] = json.dumps(session.model_dump(mode="json") | extra)
    return sid, session.csrf


@pytest.fixture
def redis() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def reader(redis: FakeRedis) -> SessionReader:
    return SessionReader(redis, idle_ttl_s=IDLE, absolute_ttl_s=ABSOLUTE)  # type: ignore[arg-type]


# --- keys and tokens -------------------------------------------------------------


def test_session_key_is_hash_not_raw_id() -> None:
    sid = new_session_id()
    key = session_key(sid)
    assert key.startswith("sess:")
    assert sid not in key
    assert len(key) == len("sess:") + 64


def test_session_ids_are_256_bit_and_unique() -> None:
    ids = {new_session_id() for _ in range(1000)}
    assert len(ids) == 1000
    assert all(len(i) == 43 for i in ids)


def test_csrf_matches() -> None:
    assert csrf_matches("abc", "abc")
    assert not csrf_matches("abc", "abd")
    assert not csrf_matches("abc", None)


# --- reader ------------------------------------------------------------------------


async def test_reads_valid_session_and_slides_ttl(redis: FakeRedis, reader: SessionReader) -> None:
    sid, _ = store(redis)

    session = await reader.read(sid)

    assert session is not None
    assert redis.ttl[session_key(sid)] == IDLE


async def test_unknown_or_malformed_sid_is_none(reader: SessionReader) -> None:
    assert await reader.read(new_session_id()) is None
    assert await reader.read("not a session id") is None


async def test_absolute_lifetime_wins_over_sliding_ttl(redis: FakeRedis, reader: SessionReader) -> None:
    sid, _ = store(redis, age=timedelta(seconds=ABSOLUTE + 1))
    assert await reader.read(sid) is None


async def test_ttl_capped_near_absolute_lifetime(redis: FakeRedis, reader: SessionReader) -> None:
    sid, _ = store(redis, age=timedelta(seconds=ABSOLUTE - 60))

    assert await reader.read(sid) is not None
    assert redis.ttl[session_key(sid)] <= 61


async def test_unknown_version_is_treated_as_logged_out(redis: FakeRedis, reader: SessionReader) -> None:
    sid, _ = store(redis, v=99)
    assert await reader.read(sid) is None


# --- dependencies ----------------------------------------------------------------


def build_app(reader: SessionReader) -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware)
    app.state.session_reader = reader

    @app.get("/me")
    async def me(session: CurrentSession) -> dict[str, str]:
        return {"role": session.role}

    @app.post("/things")
    async def create(session: CurrentSession) -> dict[str, bool]:
        return {"created": True}

    @app.get("/admin", dependencies=[Depends(require_role("admin"))])
    async def admin() -> dict[str, bool]:
        return {"admin": True}

    return app


@pytest.fixture
async def client(reader: SessionReader) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=build_app(reader))
    async with httpx.AsyncClient(transport=transport, base_url="https://test") as c:
        yield c


async def test_no_cookie_is_401(client: httpx.AsyncClient) -> None:
    response = await client.get("/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "not_authenticated"


async def test_valid_cookie_get_needs_no_csrf(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    sid, _ = store(redis)
    client.cookies.set("sid", sid)
    response = await client.get("/me")
    assert response.status_code == 200


async def test_unsafe_method_without_csrf_is_403(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    sid, _ = store(redis)
    client.cookies.set("sid", sid)
    response = await client.post("/things")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"


async def test_unsafe_method_with_wrong_csrf_is_403(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    sid, _ = store(redis)
    client.cookies.set("sid", sid)
    response = await client.post("/things", headers={"X-CSRF-Token": "guess"})
    assert response.status_code == 403


async def test_unsafe_method_with_csrf_succeeds(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    sid, csrf = store(redis)
    client.cookies.set("sid", sid)
    response = await client.post("/things", headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200


async def test_require_role_rejects_user(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    sid, _ = store(redis, role="user")
    client.cookies.set("sid", sid)
    response = await client.get("/admin")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_require_role_allows_admin(client: httpx.AsyncClient, redis: FakeRedis) -> None:
    sid, _ = store(redis, role="admin")
    client.cookies.set("sid", sid)
    response = await client.get("/admin")
    assert response.status_code == 200


async def test_require_role_without_session_is_401(client: httpx.AsyncClient) -> None:
    response = await client.get("/admin")
    assert response.status_code == 401
