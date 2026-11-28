"""Signup and credential checks, including account lockout. No FastAPI imports."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import User
from app.services.passwords import Passwords

logger = logging.getLogger(__name__)


class LoginOutcome(StrEnum):
    OK = "ok"
    NO_SUCH_USER = "no_such_user"
    BAD_PASSWORD = "bad_password"  # noqa: S105 - an outcome label, not a password
    LOCKED = "locked"


@dataclass(frozen=True)
class LoginResult:
    outcome: LoginOutcome
    user: User | None = None


@dataclass(frozen=True)
class LockoutPolicy:
    threshold: int
    duration: timedelta


async def signup(db: AsyncSession, passwords: Passwords, email: str, password: str) -> bool:
    """Create a user. Returns False if the email already exists. The API answers the same in both
    cases, so the endpoint can't be used to find out who has an account."""
    password_hash = await passwords.hash(password)  # always hash: both paths take the same time
    stmt = (
        insert(User)
        .values(email=email, password_hash=password_hash)
        .on_conflict_do_nothing(index_elements=[User.email])
        .returning(User.id)
    )
    created_id = (await db.execute(stmt)).scalar_one_or_none()
    await db.commit()
    if created_id is None:
        logger.info("signup_duplicate")
        return False
    logger.info("signup_created", extra={"user_id": str(created_id)})
    return True


async def authenticate(
    db: AsyncSession, passwords: Passwords, email: str, password: str, policy: LockoutPolicy
) -> LoginResult:
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        await passwords.burn_time(password)
        return LoginResult(LoginOutcome.NO_SUCH_USER)

    now = datetime.now(UTC)
    if user.locked_until is not None and user.locked_until > now:
        # Don't even check the password: guessing must not be able to unlock an account.
        await passwords.burn_time(password)
        return LoginResult(LoginOutcome.LOCKED, user)

    if not await passwords.verify(user.password_hash, password):
        await _record_failure(db, user, policy)
        return LoginResult(LoginOutcome.BAD_PASSWORD, user)

    values: dict[str, object] = {"failed_login_count": 0, "locked_until": None}
    if passwords.needs_rehash(user.password_hash):
        values["password_hash"] = await passwords.hash(password)
    await db.execute(update(User).where(User.id == user.id).values(**values))
    await db.commit()
    return LoginResult(LoginOutcome.OK, user)


async def _record_failure(db: AsyncSession, user: User, policy: LockoutPolicy) -> None:
    """Atomic in SQL, so parallel guesses can't race past the threshold.
    Locking resets the counter: after the lock expires the user gets a fresh set of attempts."""
    will_lock = User.failed_login_count + 1 >= policy.threshold
    stmt = (
        update(User)
        .where(User.id == user.id)
        .values(
            failed_login_count=case((will_lock, 0), else_=User.failed_login_count + 1),
            locked_until=case((will_lock, func.now() + policy.duration), else_=User.locked_until),
        )
        .returning(User.locked_until)
    )
    locked_until = (await db.execute(stmt)).scalar_one()
    await db.commit()
    if locked_until is not None and locked_until > datetime.now(UTC):
        logger.warning("account_locked", extra={"user_id": str(user.id)})


async def get_user(db: AsyncSession, user_id: object) -> User | None:
    return await db.get(User, user_id)


async def count_users(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count()).select_from(User))).scalar_one())
