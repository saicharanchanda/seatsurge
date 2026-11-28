"""Unit tests: no containers needed."""

import pytest
from argon2 import PasswordHasher
from pydantic import ValidationError

from app.schemas.auth import LoginRequest, SignupRequest
from app.services.passwords import Passwords
from app.settings import Settings


@pytest.fixture
def passwords() -> Passwords:
    return Passwords(time_cost=1, memory_kib=8 * 1024, parallelism=1)


async def test_hash_is_argon2id_and_verifies(passwords: Passwords) -> None:
    hashed = await passwords.hash("correct horse battery staple")

    assert hashed.startswith("$argon2id$")
    assert await passwords.verify(hashed, "correct horse battery staple")
    assert not await passwords.verify(hashed, "wrong")


async def test_verify_never_raises_on_garbage_hash(passwords: Passwords) -> None:
    assert not await passwords.verify("not-a-hash", "anything")


def test_weaker_hash_needs_rehash(passwords: Passwords) -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8 * 1024, parallelism=1).hash("pw")
    stronger = Passwords(time_cost=2, memory_kib=19 * 1024, parallelism=1)

    assert stronger.needs_rehash(weak)
    assert not passwords.needs_rehash(weak)


def test_default_cost_is_owasp_minimum() -> None:
    settings = Settings(db_user="u", db_password="p")
    assert (settings.argon2_memory_kib, settings.argon2_time_cost, settings.argon2_parallelism) == (
        19456,
        2,
        1,
    )


def test_email_normalised() -> None:
    body = SignupRequest(email="  Alice@Example.COM ", password="long enough password")
    assert body.email == "alice@example.com"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "a@example.com", "password": "too-short"},
        {"email": "a@example.com", "password": "x" * 129},
        {"email": "not-an-email", "password": "long enough password"},
        {"email": "same@example.com", "password": "same@example.com"},
        {"email": "a@example.com", "password": "long enough password", "role": "admin"},  # no mass assignment
    ],
)
def test_signup_validation_rejects(payload: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        SignupRequest.model_validate(payload)


def test_password_never_in_repr() -> None:
    body = LoginRequest(email="a@example.com", password="hunter2-hunter2")
    assert "hunter2" not in repr(body)
