from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import readiness_checks, settings_dep
from app.main import create_app
from app.services.health import Check
from app.settings import Settings


async def ok() -> None:
    return None


async def fail() -> None:
    raise ConnectionError("connection refused to db:5432")


@pytest.fixture
def settings() -> Settings:
    return Settings(db_user="test", db_password="test", readiness_timeout_s=0.2)


@pytest.fixture
def checks() -> dict[str, Check]:
    """Fake dependency checks; tests replace entries to simulate outages."""
    return {"postgres": ok, "redis": ok}


@pytest.fixture
def app(settings: Settings, checks: dict[str, Check]) -> FastAPI:
    application = create_app(settings)
    application.dependency_overrides[settings_dep] = lambda: settings
    application.dependency_overrides[readiness_checks] = lambda: checks
    return application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
