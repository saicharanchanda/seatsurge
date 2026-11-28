"""Fixtures for catalog tests.

Integration tests (``-m integration``) run the app in-process against the stack's Postgres (as
catalog_svc) and Redis on the host ports from .env. Isolation: Redis DBs 12 (sessions) and 13 (cache)
are flushed per test, and every test creates its own venue in its own made-up city, so list queries
only see that test's data. Sessions are planted in Redis exactly as the auth service writes them.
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

from app.api.deps import settings_dep
from app.main import create_app
from app.settings import Settings
from seatsurge_common.sessions import SessionData, new_csrf_token, new_session_id, session_key

REPO_ROOT = Path(__file__).resolve().parents[3]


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
        "db_name": env.get("POSTGRES_DB", "seatsurge"),
        "db_user": "catalog_svc",
        "db_password": env["CATALOG_DB_PASSWORD"],
        "redis_host": "127.0.0.1",
        "redis_port": int(env.get("REDIS_HOST_PORT") or 6380),
        "redis_password": env["REDIS_PASSWORD"],
        "session_redis_db": 12,
        "cache_redis_db": 13,
    }
    return Settings(**(base | overrides))


class Catalog:
    """Test client plus helpers for acting as an admin or a user."""

    def __init__(self, client: httpx.AsyncClient, app: FastAPI, settings: Settings) -> None:
        self.client = client
        self.app = app
        self.settings = settings
        self.city = f"Testville-{uuid.uuid4().hex[:10]}"
        self.csrf: str | None = None

    async def login_as(self, role: str) -> None:
        """Plant a session in Redis the way auth does, and hold its cookie."""
        sid, csrf = new_session_id(), new_csrf_token()
        session = SessionData(user_id=uuid.uuid4(), role=role, csrf=csrf, created_at=datetime.now(UTC))
        redis: Redis = self.app.state.redis_sessions
        await redis.set(session_key(sid), session.model_dump_json(), ex=300)
        self.client.cookies.set("sid", sid)
        self.csrf = csrf

    def _headers(self) -> dict[str, str]:
        return {"X-CSRF-Token": self.csrf} if self.csrf else {}

    async def post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        return await self.client.post(path, json=body, headers=self._headers())

    async def patch(self, path: str, body: dict[str, Any]) -> httpx.Response:
        return await self.client.patch(path, json=body, headers=self._headers())

    # --- data builders (as admin) ------------------------------------------------------

    async def venue(self, name: str = "Test Hall") -> uuid.UUID:
        response = await self.post(
            "/admin/venues",
            {
                "name": name,
                "city": self.city,
                "address": "1 Test Road",
                "sections": [
                    {"name": "Front", "category": "GOLD", "rows": ["A", "B"], "seats_per_row": 10},
                    {"name": "Back", "category": "SILVER", "rows": ["C", "D", "E"], "seats_per_row": 10},
                ],
            },
        )
        assert response.status_code == 201, response.text
        return uuid.UUID(response.json()["id"])

    async def event(
        self, title: str = "Test Film", category: str = "movie", language: str = "Telugu"
    ) -> uuid.UUID:
        response = await self.post(
            "/admin/events",
            {"title": title, "category": category, "language": language, "duration_min": 120},
        )
        assert response.status_code == 201, response.text
        return uuid.UUID(response.json()["id"])

    async def show(
        self,
        event_id: uuid.UUID,
        venue_id: uuid.UUID,
        in_days: float = 1,
        gold: int = 50000,
        silver: int = 30000,
    ) -> uuid.UUID:
        response = await self.post(
            "/admin/shows",
            {
                "event_id": str(event_id),
                "venue_id": str(venue_id),
                "starts_at": (datetime.now(UTC) + timedelta(days=in_days)).isoformat(),
                "price_by_category": {"GOLD": gold, "SILVER": silver},
            },
        )
        assert response.status_code == 201, response.text
        return uuid.UUID(response.json()["id"])


@pytest.fixture
async def catalog() -> AsyncIterator[Catalog]:
    settings = stack_settings()
    app = create_app(settings)
    app.dependency_overrides[settings_dep] = lambda: settings
    async with app.router.lifespan_context(app):
        for redis in (app.state.redis_sessions, app.state.redis_cache):
            try:
                await redis.flushdb()
            except OSError as exc:  # pragma: no cover - only when the stack is down
                pytest.fail(f"Redis not reachable ({exc}). Run `make up` first.")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="https://catalog.test") as client:
            yield Catalog(client, app, settings)


@pytest.fixture
async def admin(catalog: Catalog) -> Catalog:
    await catalog.login_as("admin")
    return catalog
