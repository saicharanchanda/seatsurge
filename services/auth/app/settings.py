"""Auth service settings: the shared ServiceSettings plus login security knobs (all from env)."""

from functools import lru_cache

from pydantic import Field

from seatsurge_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "auth"
    root_path: str = ""
    readiness_timeout_s: float = 2.0

    # Session cookie. Secure must stay on outside tests: browsers and curl treat http://localhost
    # as a secure origin, so local development works with it enabled.
    cookie_secure: bool = True

    # Rate limits (Redis db3, fixed windows). Checked before any password hashing.
    ratelimit_redis_db: int = Field(default=3, ge=0, le=15)
    login_ip_limit: int = Field(default=20, ge=1)
    login_ip_window_s: int = Field(default=300, ge=1)
    login_account_limit: int = Field(default=10, ge=1)
    login_account_window_s: int = Field(default=300, ge=1)
    signup_ip_limit: int = Field(default=10, ge=1)
    signup_ip_window_s: int = Field(default=3600, ge=1)

    # Account lockout (Postgres, survives a Redis flush): N consecutive failures lock the account.
    lockout_threshold: int = Field(default=5, ge=1)
    lockout_duration_s: int = Field(default=900, ge=1)

    # Argon2id cost. Defaults = OWASP minimum (19 MiB, t=2, p=1), sized for small containers.
    argon2_time_cost: int = Field(default=2, ge=1)
    argon2_memory_kib: int = Field(default=19 * 1024, ge=8 * 1024)
    argon2_parallelism: int = Field(default=1, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # required values (DB_USER, DB_PASSWORD) come from env
