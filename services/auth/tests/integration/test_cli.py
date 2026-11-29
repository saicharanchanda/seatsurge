"""`python -m app.cli create-admin` against the real database. Needs `make up`."""

from collections.abc import Callable

import pytest
from sqlalchemy import select

from app.cli import create_or_promote
from app.models import User
from app.settings import Settings
from seatsurge_common.db import create_engine, create_session_factory
from tests.conftest import PASSWORD, ClientFactory, login, new_email, signup

pytestmark = pytest.mark.integration


async def _role(settings: Settings, email: str) -> str | None:
    engine = create_engine(settings)
    try:
        async with create_session_factory(engine)() as db:
            return (await db.execute(select(User.role).where(User.email == email))).scalar_one_or_none()
    finally:
        await engine.dispose()


def _never_called() -> str:
    raise AssertionError("must not prompt for a password when promoting")


async def test_creates_admin_that_can_use_admin_routes(
    stack_settings: Callable[..., Settings], make_client: ClientFactory
) -> None:
    settings = stack_settings()
    email = new_email()

    assert await create_or_promote(settings, email, read=lambda: PASSWORD) == "created"

    assert await _role(settings, email) == "admin"
    async with make_client() as client:
        assert (await login(client, email)).json()["user"]["role"] == "admin"
        assert (await client.get("/admin/users/count")).status_code == 200


async def test_promotes_existing_user_without_asking_for_password(
    stack_settings: Callable[..., Settings], make_client: ClientFactory
) -> None:
    settings = stack_settings()
    email = new_email()
    async with make_client() as client:
        await signup(client, email)
        assert (await login(client, email)).json()["user"]["role"] == "user"

        assert await create_or_promote(settings, email, read=_never_called) == "promoted"

        # The old session (role=user) is gone: the new role applies at the next login, not in 7 days.
        assert (await client.get("/me")).status_code == 401
        assert (await login(client, email)).json()["user"]["role"] == "admin"
    assert await _role(settings, email) == "admin"
    assert await create_or_promote(settings, email, read=_never_called) == "unchanged"


async def test_weak_password_rejected_and_not_echoed(
    stack_settings: Callable[..., Settings], capsys: pytest.CaptureFixture[str]
) -> None:
    settings = stack_settings()
    email = new_email()

    with pytest.raises(SystemExit) as exc:
        await create_or_promote(settings, email, read=lambda: "short-pw")

    assert "Password rejected" in str(exc.value)
    assert "short-pw" not in str(exc.value) + capsys.readouterr().err
    assert await _role(settings, email) is None
