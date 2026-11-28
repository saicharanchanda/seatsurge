"""Hello service settings: the shared ServiceSettings plus anything service-specific."""

from functools import lru_cache

from seatsurge_common.settings import ServiceSettings


class Settings(ServiceSettings):
    service_name: str = "hello"
    # Path prefix Traefik routes to this service (it strips it before forwarding). FastAPI uses it
    # so /docs and OpenAPI links are correct when served behind the proxy.
    root_path: str = ""
    readiness_timeout_s: float = 2.0


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # required values come from env
