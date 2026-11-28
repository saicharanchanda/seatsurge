"""Worker settings: the shared ServiceSettings + RabbitMQ, plus consumer, payment simulator and sweeper."""

from functools import lru_cache

from pydantic import Field, model_validator

from seatsurge_common.messaging import RabbitSettings
from seatsurge_common.settings import ServiceSettings


class Settings(ServiceSettings, RabbitSettings):
    service_name: str = "worker"

    # Availability cache lives in booking's Redis db2; the worker invalidates it when it frees seats.
    hold_redis_db: int = Field(default=2, ge=0, le=15)

    # Consumer (ADR-0006).
    worker_prefetch: int = Field(default=10, ge=1, le=500)
    worker_max_attempts: int = Field(default=5, ge=1, le=50)
    worker_drain_timeout_s: float = Field(default=20.0, gt=0)

    # Payment simulator.
    payment_latency_ms_min: int = Field(default=200, ge=0)
    payment_latency_ms_max: int = Field(default=800, ge=0)
    payment_decline_rate: float = Field(default=0.1, ge=0, le=1)  # final: booking FAILED
    payment_error_rate: float = Field(default=0.05, ge=0, le=1)  # transient: retried

    # Expiry sweeper.
    pending_payment_timeout_s: int = Field(default=900, ge=10)
    sweep_interval_s: float = Field(default=30.0, gt=0)
    sweep_batch_size: int = Field(default=200, ge=1)

    @model_validator(mode="after")
    def _latency_range(self) -> "Settings":
        if self.payment_latency_ms_max < self.payment_latency_ms_min:
            raise ValueError("PAYMENT_LATENCY_MS_MAX must be >= PAYMENT_LATENCY_MS_MIN")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # required values (DB_USER, DB_PASSWORD) come from env
