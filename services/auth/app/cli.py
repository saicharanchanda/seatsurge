"""Operator CLI for the auth service, run inside its container:

    python -m app.cli create-admin --email admin@example.com
    python -m app.cli loadtest-sessions --count 1000 > sessions.json   (local/test only)

Creates the account with role=admin, or promotes an existing account. The password is prompted for
(hidden, entered twice) and never accepted as an argument, so it can't end up in shell history,
`ps` output or Docker logs. It is never logged or printed. Without a terminal (stdin is a pipe),
one line is read from stdin instead.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import secrets
import sys
import uuid
from collections.abc import Callable

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select, update

from app.models import User
from app.schemas.auth import Email, SignupRequest
from app.services.passwords import Passwords
from app.services.sessions import SessionWriter
from app.settings import Settings
from seatsurge_common.db import create_engine, create_session_factory
from seatsurge_common.logging import configure_logging
from seatsurge_common.redis import create_redis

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


async def _revoke_sessions(settings: Settings, user_id: uuid.UUID) -> int:
    redis = create_redis(settings, db=settings.session_redis_db)
    try:
        writer = SessionWriter(redis, settings.session_idle_ttl_s, settings.session_absolute_ttl_s)
        return await writer.revoke_all(user_id)
    finally:
        await redis.aclose()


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
                # Sessions carry the role (ADR-0003), so end the old ones: the new role applies at the next
                # login instead of whenever an old session happens to expire (up to 7 days).
                revoked = await _revoke_sessions(settings, user.id)
                logger.info("admin_promoted", extra={"user_id": str(user.id), "sessions_revoked": revoked})
                _say(f"Promoted {email} to admin and ended {revoked} session(s). They must log in again.")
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


async def create_loadtest_sessions(
    settings: Settings, count: int, prefix: str = "loadtest"
) -> list[dict[str, str]]:
    """Users `<prefix>-00000@example.com`… with one live session each, for the k6 flash sale.

    A load test from one machine can't sign up and log in 1,000 users through the API: the per-IP limits
    (and Argon2) are there precisely to stop that. This creates them directly, as auth's own code (auth
    stays the only session writer, ADR-0003), only in local/test environments. Every user gets the same
    random password hash; the password is never printed or stored anywhere else, so nobody can log in as
    these users through the API. Re-running reuses the users and adds fresh sessions.
    """
    allowed = {e.strip() for e in settings.loadtest_environments.split(",") if e.strip()}
    if settings.environment not in allowed:
        raise SystemExit(f"Refusing: ENVIRONMENT={settings.environment!r} is not one of {sorted(allowed)}.")
    emails = [f"{prefix}-{i:05d}@example.com" for i in range(count)]
    engine = create_engine(settings)
    redis = create_redis(settings, db=settings.session_redis_db)
    try:
        async with create_session_factory(engine)() as db:
            existing = set((await db.scalars(select(User.email).where(User.email.in_(emails)))).all())
            missing = [e for e in emails if e not in existing]
            if missing:
                passwords = Passwords(
                    settings.argon2_time_cost, settings.argon2_memory_kib, settings.argon2_parallelism
                )
                password_hash = await passwords.hash(secrets.token_urlsafe(32))
                db.add_all(User(email=e, password_hash=password_hash, role="user") for e in missing)
                await db.commit()
            ids = (await db.execute(select(User.email, User.id).where(User.email.in_(emails)))).all()
        user_ids = dict(ids)
        writer = SessionWriter(redis, settings.session_idle_ttl_s, settings.session_absolute_ttl_s)
        sessions = []
        for email in emails:
            sid, session = await writer.create(user_ids[email], "user")
            sessions.append({"sid": sid, "csrf": session.csrf})
        logger.info("loadtest_sessions_created", extra={"count": count, "new_users": len(missing)})
        return sessions
    finally:
        await redis.aclose()
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    admin = sub.add_parser("create-admin", help="create an admin, or promote an existing account")
    admin.add_argument("--email", required=True)
    load = sub.add_parser(
        "loadtest-sessions",
        help="local/test only: N users with one session each; prints JSON [{sid, csrf}] on stdout",
    )
    load.add_argument("--count", type=int, default=1000)
    load.add_argument("--prefix", default="loadtest")
    args = parser.parse_args(argv)

    settings = Settings()
    configure_logging(f"{settings.service_name}-cli", settings.environment, "WARNING")
    if args.command == "loadtest-sessions":
        if not 1 <= args.count <= 10_000:
            parser.error("--count must be between 1 and 10000")
        sessions = asyncio.run(create_loadtest_sessions(settings, args.count, args.prefix))
        print(json.dumps(sessions))
        return 0
    try:
        email = TypeAdapter(Email).validate_python(args.email)
    except ValidationError:
        parser.error("--email is not a valid email address")
    asyncio.run(create_or_promote(settings, email))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
