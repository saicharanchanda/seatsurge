"""Service configuration from environment variables (12-factor).

Every service subclasses :class:`ServiceSettings` and adds its own fields. Variable names are the
same for every service (``DB_USER``, ``REDIS_DB``, ...); Compose maps each service's own values onto them.
"""

from __future__ import annotations

from typing import Literal, TypedDict

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class ApiDocs(TypedDict):
    docs_url: str | None
    redoc_url: str | None
    openapi_url: str | None


class ServiceSettings(BaseSettings):
    """Settings shared by every SeatSurge service.

    Required values (no default) make a misconfigured container fail at start-up instead of at
    the first request.
    """

    model_config = SettingsConfigDict(case_sensitive=False, extra="ignore", frozen=True)

    service_name: str = Field(min_length=1)
    environment: str = "local"
    log_level: LogLevel = "INFO"

    db_host: str = "localhost"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "seatsurge"
    db_user: str = Field(min_length=1)
    db_password: SecretStr
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    db_pool_timeout_s: float = Field(default=5.0, gt=0)
    db_connect_timeout_s: float = Field(default=3.0, gt=0)
    # Replace pooled connections older than this, so a connection idle for a long time is never the one
    # a request (or /readyz) gets first. Well under typical idle cut-offs of proxies and NAT (often 1 h+).
    db_pool_recycle_s: int = Field(default=1800, ge=1)

    # /readyz: each DB check attempt gets its own timeout and is retried once; the whole readiness
    # check (all dependencies, in parallel) must finish within readiness_timeout_s.
    readiness_timeout_s: float = Field(default=5.0, gt=0)
    readiness_db_attempt_timeout_s: float = Field(default=2.0, gt=0)
    readiness_db_retries: int = Field(default=1, ge=0)

    redis_host: str = "localhost"
    redis_port: int = Field(default=6379, ge=1, le=65535)
    redis_db: int = Field(default=0, ge=0, le=15)
    redis_password: SecretStr | None = None
    redis_timeout_s: float = Field(default=2.0, gt=0)
    redis_max_connections: int = Field(default=50, ge=1)  # per client (one client per logical DB)

    # Sessions (ADR-0003): auth writes them, every service reads them. All services must agree.
    session_redis_db: int = Field(default=0, ge=0, le=15)
    session_idle_ttl_s: int = Field(default=8 * 3600, ge=1)  # sliding: refreshed on every request
    session_absolute_ttl_s: int = Field(default=7 * 24 * 3600, ge=1)  # hard cap from login time

    # Tracing (ADR-0007). Off by default so tests and CLIs need no collector.
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str = "http://alloy:4318"
    otel_sample_ratio: float = Field(default=1.0, ge=0, le=1)

    def api_docs(self) -> ApiDocs:
        """FastAPI's /docs, /redoc and /openapi.json: only in local development.

        They describe every route and parameter: handy locally, free reconnaissance anywhere else.
        Traefik doesn't route them publicly either.
        """
        if self.environment == "local":
            return ApiDocs(docs_url="/docs", redoc_url="/redoc", openapi_url="/openapi.json")
        return ApiDocs(docs_url=None, redoc_url=None, openapi_url=None)

    @property
    def database_url(self) -> URL:
        """SQLAlchemy URL for asyncpg. ``URL`` escapes the password and hides it in ``repr``."""
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
