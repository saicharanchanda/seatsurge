"""Fixtures for auth tests.

Unit tests need nothing. Integration tests (``-m integration``) run the app in-process against the
Compose stack's real Postgres (as auth_svc) and Redis, reached on the host ports from .env.
Isolation: Redis DBs 8/9 (not the live 0/3) are flushed per test, every test uses fresh emails,
and every client gets a random IP, so rate limits never leak between tests.
"""

import random
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from dotenv import dotenv_values
from fastapi import FastAPI
from redis.asyncio import Redis

from app.api.deps import settings_dep
from app.main import create_app
from app.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[3]
PASSWORD = "correct horse battery staple"  # test credential

ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


def _stack_settings(**overrides: Any) -> Settings:
    env = dotenv_values(REPO_ROOT / ".env")
    if not env:
        pytest.fail(f"{REPO_ROOT / '.env'} not found. Create it from .env.example and run `make up`.")
    base: dict[str, Any] = {
        "environment": "test",
        "log_level": "WARNING",
        # 127.0.0.1, not localhost: on Windows localhost tries IPv6 ::1 first, Docker only publishes on
        # IPv4, and a refused connection there costs ~2s of retries per connect.
        "db_host": "127.0.0.1",
        "db_port": int(env.get("POSTGRES_HOST_PORT") or 5433),
        "db_name": env.get("POSTGRES_DB", "seatsurge"),
        "db_user": "auth_svc",
        "db_password": env["AUTH_DB_PASSWORD"],
        "redis_host": "127.0.0.1",
        "redis_port": int(env.get("REDIS_HOST_PORT") or 6380),
        "redis_password": env["REDIS_PASSWORD"],
        "session_redis_db": 8,
        "ratelimit_redis_db": 9,
        "login_ip_limit": 1000,
        "login_account_limit": 1000,
        "signup_ip_limit": 1000,
        "lockout_threshold": 3,
        "lockout_duration_s": 2,
        # Cheap hashing keeps the suite fast; production cost is tested in the unit tests.
        "argon2_time_cost": 1,
        "argon2_memory_kib": 8 * 1024,
    }
    return Settings(**(base | overrides))


@pytest.fixture
def stack_settings() -> Callable[..., Settings]:
    return _stack_settings


@asynccontextmanager
async def _running_app(settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    app.dependency_overrides[settings_dep] = lambda: settings
    try:
        async with app.router.lifespan_context(app):
            yield app
    except OSError as exc:  # pragma: no cover - only when the stack is down
        pytest.fail(f"Postgres/Redis not reachable ({exc}). Run `make up` first.")


@pytest.fixture
async def make_client() -> ClientFactory:
    """``async with make_client(lockout_threshold=5) as client:`` → client for an app with those settings."""

    @asynccontextmanager
    async def factory(**overrides: Any) -> AsyncIterator[httpx.AsyncClient]:
        settings = _stack_settings(**overrides)
        async with _running_app(settings) as app:
            ip = f"10.{random.randint(0, 255)}.{random.randint(0, 255)}.{random.randint(1, 254)}"  # noqa: S311
            transport = httpx.ASGITransport(app=app, client=(ip, 40000))
            # https base URL: the session cookie is Secure, and httpx only sends Secure cookies over https.
            async with httpx.AsyncClient(transport=transport, base_url="https://auth.test") as client:
                client.app = app  # type: ignore[attr-defined]  # handy for tests that need app.state
                yield client

    # Fresh Redis test DBs for every test.
    settings = _stack_settings()
    password = settings.redis_password.get_secret_value() if settings.redis_password else None
    for db in (settings.session_redis_db, settings.ratelimit_redis_db):
        redis = Redis(host=settings.redis_host, port=settings.redis_port, db=db, password=password)
        try:
            await redis.flushdb()
        except OSError as exc:  # pragma: no cover
            pytest.fail(f"Redis not reachable ({exc}). Run `make up` first.")
        finally:
            await redis.aclose()
    return factory


@pytest.fixture
async def client(make_client: ClientFactory) -> AsyncIterator[httpx.AsyncClient]:
    async with make_client() as c:
        yield c


def new_email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@example.com"


async def signup(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> httpx.Response:
    return await client.post("/signup", json={"email": email, "password": password})


async def login(client: httpx.AsyncClient, email: str, password: str = PASSWORD) -> httpx.Response:
    return await client.post("/login", json={"email": email, "password": password})


async def signed_in(client: httpx.AsyncClient, email: str | None = None) -> tuple[str, str]:
    """Create a user and log in. Returns (email, csrf_token); the client now holds the sid cookie."""
    email = email or new_email()
    assert (await signup(client, email)).status_code == 201
    response = await login(client, email)
    assert response.status_code == 200, response.text
    return email, response.json()["csrf_token"]
