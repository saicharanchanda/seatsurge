"""Signup, login, logout and /me. Routers stay thin: checks and state changes live in app/services."""

import logging
from datetime import timedelta
from typing import cast

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    ClientIp,
    DbSession,
    PasswordsDep,
    RateLimiterDep,
    SessionWriterDep,
    SettingsDep,
    require_allowed_origin,
)
from app.schemas.auth import LoginRequest, MessageResponse, SessionResponse, SignupRequest, UserOut
from app.services import accounts
from app.services.accounts import LockoutPolicy, LoginOutcome
from app.settings import Settings
from seatsurge_common.auth import CurrentSession
from seatsurge_common.errors import AppError, RateLimitedError, UnauthorizedError
from seatsurge_common.sessions import SESSION_COOKIE, Role

logger = logging.getLogger(__name__)
router = APIRouter(tags=["auth"])

# One message for unknown email, wrong password and locked account: no user enumeration.
INVALID_CREDENTIALS = "Invalid email or password"
SIGNUP_ACCEPTED = "If this email can be registered, the account is ready. You can now log in."


def _set_session_cookie(response: Response, sid: str, settings: Settings) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        sid,
        max_age=settings.session_absolute_ttl_s,
        path="/",  # every service under /api reads it
        secure=settings.cookie_secure,
        httponly=True,  # JavaScript can't read it, so XSS can't steal the session
        samesite="lax",  # not sent on cross-site POSTs; CSRF token covers the rest
    )


def _clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        SESSION_COOKIE, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax"
    )


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=MessageResponse,
    dependencies=[Depends(require_allowed_origin)],
)
async def signup(
    body: SignupRequest,
    db: DbSession,
    passwords: PasswordsDep,
    limiter: RateLimiterDep,
    ip: ClientIp,
    settings: SettingsDep,
) -> MessageResponse:
    retry = await limiter.hit("signup_ip", ip, settings.signup_ip_limit, settings.signup_ip_window_s)
    if retry is not None:
        raise RateLimitedError(retry)
    await accounts.signup(db, passwords, body.email, body.password.get_secret_value())
    return MessageResponse(message=SIGNUP_ACCEPTED)


@router.post("/login", response_model=SessionResponse, dependencies=[Depends(require_allowed_origin)])
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    passwords: PasswordsDep,
    writer: SessionWriterDep,
    limiter: RateLimiterDep,
    ip: ClientIp,
    settings: SettingsDep,
) -> SessionResponse:
    # Rate limits first: they bound how much Argon2 work an attacker can make us do.
    for scope, subject, limit, window in (
        ("login_ip", ip, settings.login_ip_limit, settings.login_ip_window_s),
        ("login_account", body.email, settings.login_account_limit, settings.login_account_window_s),
    ):
        retry = await limiter.hit(scope, subject, limit, window)
        if retry is not None:
            logger.warning("login_rate_limited", extra={"scope": scope})
            raise RateLimitedError(retry)

    policy = LockoutPolicy(settings.lockout_threshold, timedelta(seconds=settings.lockout_duration_s))
    result = await accounts.authenticate(db, passwords, body.email, body.password.get_secret_value(), policy)
    if result.outcome is not LoginOutcome.OK or result.user is None:
        user_id = str(result.user.id) if result.user else None
        logger.info("login_failed", extra={"reason": result.outcome.value, "user_id": user_id})
        raise AppError(INVALID_CREDENTIALS, code="invalid_credentials", status_code=401)

    user = result.user
    # Session rotation: a fresh id on every login, and the previous one (if any) is destroyed.
    # This defeats session fixation (an attacker planting a known sid before the victim logs in).
    old_sid = request.cookies.get(SESSION_COOKIE)
    if old_sid:
        await writer.delete(old_sid)
    # The DB check constraint guarantees role is one of the Role literals.
    sid, session = await writer.create(user.id, cast(Role, user.role))
    _set_session_cookie(response, sid, settings)
    logger.info("login_succeeded", extra={"user_id": str(user.id)})
    return SessionResponse(
        user=UserOut(id=user.id, email=user.email, role=session.role), csrf_token=session.csrf
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    session: CurrentSession,
    writer: SessionWriterDep,
    settings: SettingsDep,
) -> None:
    # CurrentSession already enforced a valid session and CSRF token (POST).
    await writer.delete(request.cookies[SESSION_COOKIE])
    _clear_session_cookie(response, settings)
    logger.info("logout", extra={"user_id": str(session.user_id)})


@router.post("/sessions/revoke-all", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_all_sessions(
    response: Response,
    session: CurrentSession,
    writer: SessionWriterDep,
    settings: SettingsDep,
) -> None:
    """Log out everywhere: delete every session of the current user, this one included."""
    revoked = await writer.revoke_all(session.user_id)
    _clear_session_cookie(response, settings)
    logger.info("sessions_revoked", extra={"user_id": str(session.user_id), "count": revoked})


@router.get("/me", response_model=SessionResponse)
async def me(session: CurrentSession, db: DbSession) -> SessionResponse:
    user = await accounts.get_user(db, session.user_id)
    if user is None:  # account deleted after login
        raise UnauthorizedError("Authentication required")
    return SessionResponse(
        user=UserOut(id=user.id, email=user.email, role=session.role), csrf_token=session.csrf
    )
