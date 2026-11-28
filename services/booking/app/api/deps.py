"""FastAPI dependencies. Tests swap these via ``app.dependency_overrides``."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.bookings import AvailabilityCache, Stores
from app.services.catalog_client import CatalogClient
from app.services.health import Check
from app.services.holds import HoldStore
from app.settings import Settings, get_settings
from seatsurge_common import db, redis
from seatsurge_common.db import session_scope


def settings_dep() -> Settings:
    return get_settings()


async def db_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in session_scope(request.app.state.session_factory):
        yield session


def holds_dep(request: Request) -> HoldStore:
    store: HoldStore = request.app.state.holds
    return store


def catalog_dep(request: Request) -> CatalogClient:
    client: CatalogClient = request.app.state.catalog
    return client


def availability_cache_dep(request: Request) -> AvailabilityCache:
    cache: AvailabilityCache = request.app.state.availability_cache
    return cache


def stores_dep(
    holds: Annotated[HoldStore, Depends(holds_dep)],
    catalog: Annotated[CatalogClient, Depends(catalog_dep)],
    cache: Annotated[AvailabilityCache, Depends(availability_cache_dep)],
) -> Stores:
    return Stores(holds=holds, catalog=catalog, cache=cache)


def readiness_checks(request: Request) -> dict[str, Check]:
    state = request.app.state
    settings: Settings = state.settings
    return {
        "postgres": partial(
            db.ping,
            state.db_engine,
            timeout_s=settings.readiness_db_attempt_timeout_s,
            retries=settings.readiness_db_retries,
        ),
        "redis": partial(redis.ping, state.redis_holds),
    }


SettingsDep = Annotated[Settings, Depends(settings_dep)]
DbSession = Annotated[AsyncSession, Depends(db_session)]
HoldsDep = Annotated[HoldStore, Depends(holds_dep)]
CatalogDep = Annotated[CatalogClient, Depends(catalog_dep)]
AvailabilityCacheDep = Annotated[AvailabilityCache, Depends(availability_cache_dep)]
StoresDep = Annotated[Stores, Depends(stores_dep)]
