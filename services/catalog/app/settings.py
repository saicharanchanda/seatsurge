"""Catalog service settings: the shared ServiceSettings plus cache and display settings."""

from functools import lru_cache

from pydantic import Field

from seatsurge_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "catalog"
    root_path: str = ""

    # Cache-aside in Redis db1. Short TTLs bound staleness if an invalidation is ever missed.
    cache_redis_db: int = Field(default=1, ge=0, le=15)
    cache_event_list_ttl_s: int = Field(default=60, ge=1)
    cache_show_ttl_s: int = Field(default=300, ge=1)

    # Dates in filters ("shows on 2026-12-05") are calendar days in this time zone.
    timezone: str = "Asia/Kolkata"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # required values (DB_USER, DB_PASSWORD) come from env
