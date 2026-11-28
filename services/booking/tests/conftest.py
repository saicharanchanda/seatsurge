"""Fixtures for booking tests.

Integration tests (``-m integration``) run the app in-process against the stack's Postgres and Redis, in
isolated test resources prepared by ``make test-env``: database ``seatsurge_test`` (so the stack's outbox
relay never sees test rows), Redis DBs 14 (sessions) and 15 (holds), RabbitMQ vhost ``seatsurge-test``.
Catalog is replaced by an in-memory fake: each test creates its own shows with fresh UUIDs.
"""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from dotenv import dotenv_values
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import text

from app.api.deps import catalog_dep, settings_dep
from app.main import create_app
from app.services.catalog_client import CatalogClient, SeatInfo, ShowInfo
from app.settings import Settings
from seatsurge_common.errors import NotFoundError
from seatsurge_common.sessions import SessionData, new_csrf_token, new_session_id, session_key

REPO_ROOT = Path(__file__).resolve().parents[3]
TEST_DB = "seatsurge_test"


def stack_settings(**overrides: Any) -> Settings:
    env = dotenv_values(REPO_ROOT / ".env")
    if not env:
        pytest.fail(f"{REPO_ROOT / '.env'} not found. Create it from .env.example and run `make up`.")
    base: dict[str, Any] = {
        "environment": "test",
        "log_level": "WARNING",
        # 127.0.0.1, not localhost: on Windows localhost tries IPv6 first (~2s per connect).
        "db_host": "127.0.0.1",
        "db_port": int(env.get("POSTGRES_HOST_PORT") or 5433),
        "db_name": TEST_DB,
        "db_user": "booking_svc",
        "db_password": env["BOOKING_DB_PASSWORD"],
        "db_pool_size": 20,
        "db_max_overflow": 40,
        "db_pool_timeout_s": 30,
        "redis_host": "127.0.0.1",
        "redis_port": int(env.get("REDIS_HOST_PORT") or 6380),
        "redis_password": env["REDIS_PASSWORD"],
        "session_redis_db": 14,
        "hold_redis_db": 15,
        "rabbitmq_host": "127.0.0.1",
        "rabbitmq_port": int(env.get("RABBITMQ_HOST_PORT") or 5673),
        "rabbitmq_user": env["RABBITMQ_DEFAULT_USER"],
        "rabbitmq_password": env["RABBITMQ_DEFAULT_PASS"],
        "rabbitmq_vhost": "seatsurge-test",
    }
    return Settings(**(base | overrides))


class FakeCatalog(CatalogClient):
    """In-memory catalog: tests register shows; unknown ids are 404 like the real service."""

    def __init__(self) -> None:
        super().__init__(http=None, cache_s=0)  # type: ignore[arg-type]
        self.shows: dict[uuid.UUID, ShowInfo] = {}

    async def get_show(self, show_id: uuid.UUID, *, fresh: bool = False) -> ShowInfo:
        show = self.shows.get(show_id)
        if show is None:
            raise NotFoundError("Show not found")
        return show

    def add_show(
        self,
        seats: int = 20,
        *,
        starts_in: timedelta = timedelta(days=1),
        status: str = "scheduled",
        gold: int = 50000,
        silver: int = 30000,
    ) -> ShowInfo:
        """A show whose first half of seats is GOLD and the rest SILVER."""
        seat_map = {
            uuid.uuid4(): SeatInfo("GOLD" if n < seats // 2 else "SILVER", f"Hall · A{n + 1}")
            for n in range(seats)
        }
        show = ShowInfo(
            id=uuid.uuid4(),
            starts_at=datetime.now(UTC) + starts_in,
            status=status,
            venue_id=uuid.uuid4(),
            price_by_category={"GOLD": gold, "SILVER": silver},
            seats=seat_map,
        )
        self.shows[show.id] = show
        return show


class User:
    """One logged-in browser: its own cookie jar and CSRF token, sharing the app."""

    def __init__(self, app: FastAPI, role: str = "user") -> None:
        self.app = app
        self.user_id = uuid.uuid4()
        self.role = role
        self.sid = new_session_id()
        self.csrf = new_csrf_token()
        transport = httpx.ASGITransport(app=app)
        self.client = httpx.AsyncClient(transport=transport, base_url="https://booking.test")
        self.client.cookies.set("sid", self.sid)

    async def login(self) -> "User":
        session = SessionData(
            user_id=self.user_id, role=self.role, csrf=self.csrf, created_at=datetime.now(UTC)
        )
        redis: Redis = self.app.state.redis_sessions
        await redis.set(session_key(self.sid), session.model_dump_json(), ex=600)
        return self

    async def hold(self, show: ShowInfo, seat_ids: list[uuid.UUID]) -> httpx.Response:
        return await self.client.post(
            "/holds",
            json={"show_id": str(show.id), "seat_ids": [str(s) for s in seat_ids]},
            headers={"X-CSRF-Token": self.csrf},
        )

    async def confirm(self, hold_id: str, key: str | None = None) -> httpx.Response:
        return await self.client.post(
            "/bookings",
            json={"hold_id": hold_id},
            headers={"X-CSRF-Token": self.csrf, "Idempotency-Key": key or uuid.uuid4().hex},
        )

    async def release(self, hold_id: str) -> httpx.Response:
        return await self.client.delete(f"/holds/{hold_id}", headers={"X-CSRF-Token": self.csrf})


class Stack:
    def __init__(self, app: FastAPI, catalog: FakeCatalog, settings: Settings) -> None:
        self.app = app
        self.catalog = catalog
        self.settings = settings
        self._users: list[User] = []

    async def user(self, role: str = "user") -> User:
        user = await User(self.app, role).login()
        self._users.append(user)
        return user

    async def sql(self, query: str, **params: Any) -> list[Any]:
        async with self.app.state.db_engine.connect() as conn:
            return list((await conn.execute(text(query), params)).all())

    async def aclose(self) -> None:
        for user in self._users:
            await user.client.aclose()


async def make_stack(settings: Settings) -> AsyncIterator[Stack]:
    app = create_app(settings)
    catalog = FakeCatalog()
    app.dependency_overrides[settings_dep] = lambda: settings
    app.dependency_overrides[catalog_dep] = lambda: catalog
    async with app.router.lifespan_context(app):
        for redis in (app.state.redis_sessions, app.state.redis_holds):
            try:
                await redis.flushdb()
            except OSError as exc:  # pragma: no cover - only when the stack is down
                pytest.fail(f"Redis not reachable ({exc}). Run `make up` first.")
        stack = Stack(app, catalog, settings)
        try:
            yield stack
        finally:
            await stack.aclose()


@pytest.fixture
async def stack() -> AsyncIterator[Stack]:
    async for s in make_stack(stack_settings()):
        yield s
