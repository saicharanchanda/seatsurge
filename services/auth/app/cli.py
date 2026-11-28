"""Operator CLI for the auth service, run inside its container:

    python -m app.cli create-admin --email admin@example.com

Creates the account with role=admin, or promotes an existing account. The password is prompted for
(hidden, entered twice) and never accepted as an argument, so it can't end up in shell history,
`ps` output or Docker logs. It is never logged or printed. Without a terminal (stdin is a pipe),
one line is read from stdin instead.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import logging
import sys
from collections.abc import Callable

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, update

from app.models import User
from app.schemas.auth import Email, SignupRequest
from app.services.passwords import Passwords
from app.settings import Settings
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.logging import configure_logging

logger = logging.getLogger("app.cli")

PasswordReader = Callable[[], str]


def read_password() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New admin password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise SystemExit("Passwords do not match.")
    return first


def _say(message: str) -> None:
    print(message, file=sys.stderr)  # human output; stdout stays empty for scripting


async def create_or_promote(settings: Settings, email: str, read: PasswordReader = read_password) -> str:
    """Returns "created", "promoted" or "unchanged"."""
    engine = create_engine(settings)
    try:
        async with create_session_factory(engine)() as db:
            user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
            if user is not None:
                if user.role == "admin":
                    _say(f"{email} is already an admin. Nothing changed.")
                    return "unchanged"
                await db.execute(update(User).where(User.id == user.id).values(role="admin"))
                await db.commit()
                logger.info("admin_promoted", extra={"user_id": str(user.id)})
                _say(f"Promoted {email} to admin. They must log in again for the new role to apply.")
                return "promoted"

            try:
                body = SignupRequest(email=email, password=read())
            except ValidationError as exc:
                problems = "; ".join(e["msg"] for e in exc.errors())  # messages only, never the input
                raise SystemExit(f"Password rejected: {problems}") from None
            passwords = Passwords(
                settings.argon2_time_cost, settings.argon2_memory_kib, settings.argon2_parallelism
            )
            user = User(
                email=body.email,
                password_hash=await passwords.hash(body.password.get_secret_value()),
                role="admin",
            )
            db.add(user)
            await db.commit()
            logger.info("admin_created", extra={"user_id": str(user.id)})
            _say(f"Created admin {email}.")
            return "created"
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create an admin, or promote an existing account")
    admin.add_argument("--email", required=True)
    args = parser.parse_args(argv)

    settings = Settings()
    configure_logging(f"{settings.service_name}-cli", settings.environment, "WARNING")
    try:
        email = TypeAdapter(Email).validate_python(args.email)
    except ValidationError:
        parser.error("--email is not a valid email address")
    asyncio.run(create_or_promote(settings, email))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
