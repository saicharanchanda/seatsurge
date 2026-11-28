"""Booking service settings: the shared ServiceSettings plus holds, catalog access, RabbitMQ and relay."""

from functools import lru_cache

from pydantic import Field

from seatsurge_common.messaging import RabbitSettings
from seatsurge_common.settings import ServiceSettings


class Settings(ServiceSettings, RabbitSettings):
    service_name: str = "booking"
    root_path: str = ""

    # Seat holds (Redis db2, ADR-0005).
    hold_redis_db: int = Field(default=2, ge=0, le=15)
    hold_ttl_s: int = Field(default=300, ge=5, le=3600)
    hold_max_seats: int = Field(default=10, ge=1, le=50)

    # Availability (booked + held seat ids) is cached briefly and invalidated on every change.
    availability_cache_ttl_ms: int = Field(default=1000, ge=0, le=60_000)

    # Catalog's internal URL (not through Traefik). Holds may use a show read up to this many seconds
    # old; confirmations always read fresh so the price snapshot is current.
    catalog_url: str = "http://catalog:8000"
    catalog_timeout_s: float = Field(default=2.0, gt=0)
    catalog_show_cache_s: float = Field(default=5.0, ge=0)

    # Outbox relay (python -m app.relay).
    relay_batch_size: int = Field(default=100, ge=1, le=1000)
    relay_idle_sleep_s: float = Field(default=0.2, gt=0)
    relay_error_backoff_s: float = Field(default=2.0, gt=0)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # required values (DB_USER, DB_PASSWORD) come from env
