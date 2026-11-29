import pytest
from pydantic import ValidationError

from seatsurge_common.settings import ServiceSettings

BASE_ENV = {"SERVICE_NAME": "svc", "DB_USER": "svc_user", "DB_PASSWORD": "p@ss:w/rd"}


def test_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key, value in {**BASE_ENV, "DB_POOL_SIZE": "12", "REDIS_DB": "2"}.items():
        monkeypatch.setenv(key, value)

    settings = ServiceSettings()

    assert settings.service_name == "svc"
    assert settings.db_pool_size == 12
    assert settings.redis_db == 2


def test_missing_required_values_fail_fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DB_PASSWORD", raising=False)
    with pytest.raises(ValidationError):
        ServiceSettings(service_name="svc", db_user="u")


def test_database_url_escapes_and_hides_password() -> None:
    settings = ServiceSettings(service_name="svc", db_user="svc_user", db_password="p@ss:w/rd")

    url = settings.database_url

    assert url.drivername == "postgresql+asyncpg"
    assert url.password == "p@ss:w/rd"
    assert "p@ss" not in str(url)  # rendered as *** so it can't leak into logs
    assert "p@ss" not in repr(settings)


def test_rejects_invalid_redis_db() -> None:
    with pytest.raises(ValidationError):
        ServiceSettings(service_name="s", db_user="u", db_password="p", redis_db=16)


def test_api_docs_only_in_local() -> None:
    local = ServiceSettings(service_name="x", db_user="u", db_password="p", environment="local")
    prod = ServiceSettings(service_name="x", db_user="u", db_password="p", environment="prod")
    assert local.api_docs()["docs_url"] == "/docs"
    assert prod.api_docs() == {"docs_url": None, "redoc_url": None, "openapi_url": None}
