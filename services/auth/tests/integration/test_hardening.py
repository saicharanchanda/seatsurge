"""Phase 7 hardening: log out everywhere, Origin allow-list, load-test sessions. Needs `make up`."""

from collections.abc import Callable

import pytest

from app.cli import create_loadtest_sessions
from app.settings import Settings
from seatsurge_common.redis import create_redis
from seatsurge_common.sessions import SessionReader
from tests.conftest import ClientFactory, login, new_email, signed_in

pytestmark = pytest.mark.integration


async def test_revoke_all_logs_out_every_device(make_client: ClientFactory) -> None:
    async with make_client() as laptop, make_client() as phone:
        email, laptop_csrf = await signed_in(laptop)
        assert (await login(phone, email)).status_code == 200
        assert (await phone.get("/me")).status_code == 200

        response = await laptop.post("/sessions/revoke-all", headers={"X-CSRF-Token": laptop_csrf})

        assert response.status_code == 204
        assert (await laptop.get("/me")).status_code == 401
        assert (await phone.get("/me")).status_code == 401  # the other device too


async def test_revoke_all_needs_csrf(client: object) -> None:
    import httpx  # noqa: PLC0415

    assert isinstance(client, httpx.AsyncClient)
    await signed_in(client)
    response = await client.post("/sessions/revoke-all")
    assert (response.status_code, response.json()["error"]["code"]) == (403, "csrf_failed")
    assert (await client.get("/me")).status_code == 200


async def test_logout_removes_the_session_from_the_users_index(make_client: ClientFactory) -> None:
    async with make_client() as client:
        _, csrf = await signed_in(client)
        me = (await client.get("/me")).json()
        redis = client.app.state.redis_sessions  # type: ignore[attr-defined]

        assert await redis.scard(f"user_sess:{me['user']['id']}") == 1
        assert (await client.post("/logout", headers={"X-CSRF-Token": csrf})).status_code == 204
        assert await redis.scard(f"user_sess:{me['user']['id']}") == 0


@pytest.mark.parametrize(
    ("origin", "allowed"),
    [
        (None, True),  # curl and other non-browser clients
        ("http://localhost:8080", True),
        ("http://127.0.0.1:8080", True),
        ("https://evil.example", False),
        ("null", False),  # sandboxed iframes, file:// pages
    ],
)
async def test_login_and_signup_check_the_origin(
    make_client: ClientFactory, origin: str | None, allowed: bool
) -> None:
    headers = {} if origin is None else {"Origin": origin}
    async with make_client() as client:
        email = new_email()
        signup = await client.post(
            "/signup", json={"email": email, "password": "a long enough password"}, headers=headers
        )
        logged_in = await client.post(
            "/login", json={"email": email, "password": "a long enough password"}, headers=headers
        )

    if allowed:
        assert (signup.status_code, logged_in.status_code) == (201, 200)
    else:
        assert signup.status_code == logged_in.status_code == 403
        assert logged_in.json()["error"]["code"] == "origin_not_allowed"


async def test_loadtest_sessions_are_valid_sessions(stack_settings: Callable[..., Settings]) -> None:
    settings = stack_settings()

    sessions = await create_loadtest_sessions(settings, 3, prefix="pytest-loadtest")

    assert len(sessions) == 3
    redis = create_redis(settings, db=settings.session_redis_db)
    try:
        reader = SessionReader(redis, settings.session_idle_ttl_s, settings.session_absolute_ttl_s)
        found = [await reader.read(s["sid"]) for s in sessions]
    finally:
        await redis.aclose()
    assert all(s is not None and s.role == "user" for s in found)
    assert [s.csrf for s in found if s] == [s["csrf"] for s in sessions]


async def test_loadtest_sessions_refused_outside_local_and_test(
    stack_settings: Callable[..., Settings],
) -> None:
    with pytest.raises(SystemExit, match="Refusing"):
        await create_loadtest_sessions(stack_settings(environment="prod"), 1)
