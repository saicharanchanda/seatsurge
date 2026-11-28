"""Auth behaviour against real Postgres + Redis (in-process app). Needs `make up`."""

import asyncio
import hashlib

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update

from app.models import User
from tests.conftest import PASSWORD, ClientFactory, login, new_email, signed_in, signup

pytestmark = pytest.mark.integration


def _app(client: httpx.AsyncClient) -> FastAPI:
    app: FastAPI = client.app  # type: ignore[attr-defined]
    return app


def _sid(client: httpx.AsyncClient) -> str:
    sid = client.cookies.get("sid")
    assert sid
    return sid


# --- happy path ------------------------------------------------------------------


async def test_signup_login_me_logout(client: httpx.AsyncClient) -> None:
    email = new_email()

    assert (await signup(client, email)).status_code == 201

    response = await login(client, email)
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["email"] == email
    assert body["user"]["role"] == "user"
    csrf = body["csrf_token"]

    me = await client.get("/me")
    assert me.status_code == 200
    assert me.json()["user"]["email"] == email
    assert me.json()["csrf_token"] == csrf  # the SPA can recover the token after a page reload

    assert (await client.post("/logout", headers={"X-CSRF-Token": csrf})).status_code == 204
    assert (await client.get("/me")).status_code == 401


async def test_session_cookie_flags(client: httpx.AsyncClient) -> None:
    email = new_email()
    await signup(client, email)

    cookie = (await login(client, email)).headers["set-cookie"].lower()

    for flag in ("httponly", "secure", "samesite=lax", "path=/", "max-age=604800"):
        assert flag in cookie


async def test_email_is_case_insensitive(client: httpx.AsyncClient) -> None:
    email = new_email()
    await signup(client, email)
    assert (await login(client, email.upper())).status_code == 200


async def test_session_stored_under_hash_not_raw_id(client: httpx.AsyncClient) -> None:
    await signed_in(client)
    sid = _sid(client)
    redis = _app(client).state.redis_sessions

    keys = [k async for k in redis.scan_iter("sess:*")]

    assert f"sess:{hashlib.sha256(sid.encode()).hexdigest()}" in keys
    assert not any(sid in k for k in keys)


# --- no user enumeration -----------------------------------------------------------


async def test_wrong_password_and_unknown_email_look_identical(client: httpx.AsyncClient) -> None:
    email = new_email()
    await signup(client, email)

    wrong_password = await login(client, email, "not the password")
    unknown_email = await login(client, new_email(), "not the password")

    assert wrong_password.status_code == unknown_email.status_code == 401
    a, b = wrong_password.json()["error"], unknown_email.json()["error"]
    assert (
        (a["code"], a["message"])
        == (b["code"], b["message"])
        == ("invalid_credentials", "Invalid email or password")
    )


async def test_duplicate_signup_gets_same_response(client: httpx.AsyncClient) -> None:
    email = new_email()
    first, second = await signup(client, email), await signup(client, email)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()


async def test_weak_password_rejected_without_echo(client: httpx.AsyncClient) -> None:
    response = await signup(client, new_email(), "short-pw")
    assert response.status_code == 422
    assert "short-pw" not in response.text


# --- lockout and rate limiting ---------------------------------------------------


async def test_lockout_after_n_failures(make_client: ClientFactory) -> None:
    async with make_client(lockout_threshold=3, lockout_duration_s=2) as client:
        email = new_email()
        await signup(client, email)
        for _ in range(3):
            assert (await login(client, email, "wrong password")).status_code == 401

        locked = await login(client, email)  # correct password, but locked
        assert locked.status_code == 401
        assert locked.json()["error"]["message"] == "Invalid email or password"  # same as any failure

        await asyncio.sleep(2.2)
        assert (await login(client, email)).status_code == 200


async def test_success_resets_failure_count(make_client: ClientFactory) -> None:
    async with make_client(lockout_threshold=3) as client:
        email = new_email()
        await signup(client, email)
        for _ in range(2):
            await login(client, email, "wrong password")
        assert (await login(client, email)).status_code == 200
        for _ in range(2):
            await login(client, email, "wrong password")
        assert (await login(client, email)).status_code == 200  # would be locked if the count hadn't reset


async def test_login_rate_limited_per_ip(make_client: ClientFactory) -> None:
    async with make_client(login_ip_limit=3) as client:
        for _ in range(3):
            await login(client, new_email(), "whatever")

        response = await login(client, new_email(), "whatever")

        assert response.status_code == 429
        assert response.json()["error"]["code"] == "rate_limited"
        assert int(response.headers["retry-after"]) >= 1


async def test_login_rate_limited_per_account_across_ips(make_client: ClientFactory) -> None:
    email = new_email()
    async with make_client(login_account_limit=2) as first:
        for _ in range(2):
            await login(first, email, "whatever")
    async with make_client(login_account_limit=2) as second:  # different random IP, same account
        assert (await login(second, email, "whatever")).status_code == 429


async def test_signup_rate_limited_per_ip(make_client: ClientFactory) -> None:
    async with make_client(signup_ip_limit=2) as client:
        for _ in range(2):
            await signup(client, new_email())
        assert (await signup(client, new_email())).status_code == 429


# --- session lifetime ----------------------------------------------------------------


async def test_idle_session_expires(make_client: ClientFactory) -> None:
    async with make_client(session_idle_ttl_s=1) as client:
        await signed_in(client)
        await asyncio.sleep(1.5)
        assert (await client.get("/me")).status_code == 401


async def test_activity_slides_idle_ttl(make_client: ClientFactory) -> None:
    async with make_client(session_idle_ttl_s=2) as client:
        await signed_in(client)
        for _ in range(3):  # 3 x 1.2s = 3.6s total, longer than the 2s idle TTL
            await asyncio.sleep(1.2)
            assert (await client.get("/me")).status_code == 200


async def test_absolute_lifetime_ends_active_session(make_client: ClientFactory) -> None:
    async with make_client(session_idle_ttl_s=60, session_absolute_ttl_s=1) as client:
        await signed_in(client)
        await asyncio.sleep(1.5)
        assert (await client.get("/me")).status_code == 401


# --- CSRF, logout, rotation --------------------------------------------------------


async def test_logout_without_csrf_is_rejected(client: httpx.AsyncClient) -> None:
    await signed_in(client)

    response = await client.post("/logout")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf_failed"
    assert (await client.get("/me")).status_code == 200  # still logged in


async def test_logout_with_wrong_csrf_is_rejected(client: httpx.AsyncClient) -> None:
    await signed_in(client)
    response = await client.post("/logout", headers={"X-CSRF-Token": "forged-token"})
    assert response.status_code == 403


async def test_logout_invalidates_session_server_side(client: httpx.AsyncClient) -> None:
    _, csrf = await signed_in(client)
    old_sid = _sid(client)

    await client.post("/logout", headers={"X-CSRF-Token": csrf})
    client.cookies.set("sid", old_sid)  # replay the old cookie

    assert (await client.get("/me")).status_code == 401


async def test_login_rotates_session_id(client: httpx.AsyncClient) -> None:
    email, _ = await signed_in(client)
    first_sid = _sid(client)

    await login(client, email)  # sends first_sid along
    second_sid = _sid(client)

    assert second_sid != first_sid
    client.cookies.set("sid", first_sid)
    assert (await client.get("/me")).status_code == 401


# --- roles ---------------------------------------------------------------------------


async def test_user_cannot_access_admin_routes(client: httpx.AsyncClient) -> None:
    await signed_in(client)

    response = await client.get("/admin/users/count")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"


async def test_anonymous_gets_401_on_admin_routes(client: httpx.AsyncClient) -> None:
    assert (await client.get("/admin/users/count")).status_code == 401


async def test_admin_can_access_admin_routes(client: httpx.AsyncClient) -> None:
    email = new_email()
    await signup(client, email)
    async with _app(client).state.session_factory() as db:
        await db.execute(update(User).where(User.email == email).values(role="admin"))
        await db.commit()

    response = await login(client, email, PASSWORD)  # role is read into the session at login
    assert response.json()["user"]["role"] == "admin"
    count = await client.get("/admin/users/count")

    assert count.status_code == 200
    assert count.json()["users"] >= 1
