"""FastAPI dependencies. Tests swap these via ``app.dependency_overrides``."""

from functools import partial

from fastapi import Request

from app.services.health import Check
from app.settings import Settings, get_settings
from seatsurge_common import db, redis


def settings_dep() -> Settings:
    return get_settings()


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
        "redis": partial(redis.ping, state.redis),
    }
