"""Standard error response for every service.

Every error, whether raised on purpose, a validation failure or an unhandled bug, returns the same shape:

    {"error": {"code": "not_found", "message": "...", "request_id": "...", "details": null}}

Clients and the frontend handle one format, and ``request_id`` lets support find the log line.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from http import HTTPStatus
from typing import Any

import sqlalchemy.exc
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.exceptions import RedisError
from starlette.exceptions import HTTPException as StarletteHTTPException

from seatsurge_common.logging import request_id_ctx

logger = logging.getLogger(__name__)


class ErrorDetail(BaseModel):
    """One problem with the request, e.g. a field that failed validation."""

    field: str | None = None
    message: str


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str | None = None
    details: list[ErrorDetail] | None = None


class ErrorResponse(BaseModel):
    """Body of every non-2xx response. Use in ``responses=`` for OpenAPI docs."""

    error: ErrorBody


class AppError(Exception):
    """Raise from service code for an expected failure with a stable, machine-readable code."""

    status_code: int = 400
    code: str = "bad_request"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        details: list[ErrorDetail] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        self.details = details
        self.headers = headers


class UnauthorizedError(AppError):
    """No valid session. Deliberately says nothing about *why* (expired, unknown, malformed)."""

    status_code = 401
    code = "not_authenticated"


class ForbiddenError(AppError):
    status_code = 403
    code = "forbidden"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, retry_after_s: int, message: str = "Too many requests, try again later") -> None:
        super().__init__(message, headers={"Retry-After": str(max(1, retry_after_s))})


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: list[ErrorDetail] | None = None,
    headers: Mapping[str, str] | None = None,
) -> JSONResponse:
    body = ErrorResponse(
        error=ErrorBody(code=code, message=message, request_id=request_id_ctx.get(), details=details)
    )
    return JSONResponse(status_code=status_code, content=body.model_dump(), headers=headers)


def _status_code_slug(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase.lower().replace(" ", "_").replace("-", "_")
    except ValueError:
        return "error"


# Starlette types handlers as (Request, Exception); each is registered for one class only, so the
# isinstance guards never trip. They are explicit checks, not asserts (asserts vanish under -O).


async def _handle_app_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):
        raise exc
    return error_response(exc.status_code, exc.code, exc.message, exc.details, headers=exc.headers)


async def _handle_http_exception(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    message = exc.detail if isinstance(exc.detail, str) else HTTPStatus(exc.status_code).phrase
    return error_response(exc.status_code, _status_code_slug(exc.status_code), message, headers=exc.headers)


def _field_path(loc: Any) -> str | None:
    return ".".join(str(part) for part in loc) or None


async def _handle_validation_error(_: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    # Deliberately drop the "input" field from each error: it can contain passwords or tokens.
    details = [
        ErrorDetail(field=_field_path(err.get("loc", ())), message=str(err.get("msg", "")))
        for err in exc.errors()
    ]
    return error_response(422, "validation_error", "Request validation failed", details)


# A dependency outage (Redis or Postgres down, restarting, or the pool exhausted) is not a bug: answer
# 503 + Retry-After so clients and load balancers back off and retry, and log one line instead of a stack
# trace per request. Found in the failure drills (docs/results/failure-drills.md).
DEPENDENCY_ERRORS: tuple[type[BaseException], ...] = (
    RedisError,
    sqlalchemy.exc.OperationalError,
    sqlalchemy.exc.InterfaceError,
    sqlalchemy.exc.TimeoutError,
    ConnectionError,
    TimeoutError,
)


async def _handle_dependency_error(_: Request, exc: Exception) -> JSONResponse:
    logger.warning("dependency_unavailable", extra={"error": type(exc).__name__})
    return error_response(
        503,
        "dependency_unavailable",
        "A backing service is temporarily unavailable, try again shortly",
        headers={"Retry-After": "5"},
    )


def is_connection_problem(exc: sqlalchemy.exc.DBAPIError) -> bool:
    """True for "the database is unreachable or restarting", False for a real query error.

    During a Postgres restart asyncpg raises CannotConnectNowError ("the database system is shutting down"),
    which SQLAlchemy wraps as a plain DBAPIError, not OperationalError. SQLSTATE class 08 (connection
    exception) and 57P01 to 57P03 (admin/crash shutdown, cannot connect now) are outages; anything else
    (syntax, constraint, permission) is a bug and stays a 500.
    """
    if exc.connection_invalidated:
        return True
    sqlstate = str(getattr(exc.orig, "sqlstate", "") or "")
    return sqlstate.startswith("08") or sqlstate in {"57P01", "57P02", "57P03"}


async def _handle_db_error(request: Request, exc: Exception) -> JSONResponse:
    if isinstance(exc, sqlalchemy.exc.DBAPIError) and is_connection_problem(exc):
        return await _handle_dependency_error(request, exc)
    return await _handle_unexpected(request, exc)


async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_exception", exc_info=exc)
    return error_response(500, "internal_error", "Internal server error")


def install_error_handlers(app: FastAPI) -> None:
    """Register handlers so every error uses :class:`ErrorResponse`."""
    handlers: dict[Any, Any] = {
        AppError: _handle_app_error,
        StarletteHTTPException: _handle_http_exception,
        RequestValidationError: _handle_validation_error,
        sqlalchemy.exc.DBAPIError: _handle_db_error,
        **dict.fromkeys(DEPENDENCY_ERRORS, _handle_dependency_error),
        Exception: _handle_unexpected,
    }
    for exc_class, handler in handlers.items():
        app.add_exception_handler(exc_class, handler)
