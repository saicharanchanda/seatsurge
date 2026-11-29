"""ASGI middleware: request id propagation and one access-log line per request."""

from __future__ import annotations

import asyncio
import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from seatsurge_common.errors import error_response
from seatsurge_common.logging import request_id_ctx
from seatsurge_common.metrics import HTTP_REQUEST_DURATION

REQUEST_ID_HEADER = "x-request-id"
# Accept a caller-supplied id only if it is short and harmless (it ends up in logs and headers).
_VALID_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")

access_logger = logging.getLogger("seatsurge.access")
logger = logging.getLogger(__name__)


class RequestContextMiddleware:
    """Set ``request_id`` for the request, echo it in ``X-Request-ID``, and log the access line.

    Traefik or the caller may send ``X-Request-ID``; otherwise a new one is generated.
    Also turns unhandled exceptions into the standard 500 :class:`~seatsurge_common.errors.ErrorResponse`.
    Pure ASGI (not BaseHTTPMiddleware) so it adds no overhead and works with streaming responses.
    """

    def __init__(
        self,
        app: ASGIApp,
        skip_paths: frozenset[str] = frozenset({"/healthz"}),
        unmetered_paths: frozenset[str] = frozenset({"/healthz", "/readyz", "/metrics"}),
        deadline_s: float = 8.0,
    ) -> None:
        self.app = app
        self.skip_paths = skip_paths
        self.unmetered_paths = unmetered_paths
        self.deadline_s = deadline_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = _header(scope, REQUEST_ID_HEADER)
        request_id = incoming if incoming and _VALID_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        token = request_id_ctx.set(request_id)
        status_code = 500
        response_started = False
        start = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                headers = list(message.get("headers", []))
                headers.append((REQUEST_ID_HEADER.encode(), request_id.encode()))
                message["headers"] = headers
            await send(message)

        try:
            # A request deadline: a dependency that hangs (e.g. Redis gone and its DNS name resolving
            # slowly, found in the failure drills) becomes a fast 503 instead of tying up the client.
            async with asyncio.timeout(self.deadline_s):
                await self.app(scope, receive, send_wrapper)
        except TimeoutError:
            logger.warning("request_deadline_exceeded", extra={"deadline_s": self.deadline_s})
            if response_started:
                raise
            response = error_response(
                503,
                "deadline_exceeded",
                "The request took too long, try again shortly",
                headers={"Retry-After": "5"},
            )
            await response(scope, receive, send_wrapper)
        except Exception:
            # Starlette's own 500 handler runs outside this middleware, where request_id is gone.
            # Answer here instead, so the 500 carries request_id in both the body and the header.
            logger.exception("unhandled_exception")
            if response_started:
                raise
            response = error_response(500, "internal_error", "Internal server error")
            await response(scope, receive, send_wrapper)
        finally:
            path: str = scope.get("path", "")
            duration = time.perf_counter() - start
            if path not in self.unmetered_paths:
                # The router stores the matched route in the (shared) scope; unmatched paths are one bucket.
                route = getattr(scope.get("route"), "path", None) or "unmatched"
                HTTP_REQUEST_DURATION.labels(scope.get("method", ""), route, str(status_code)).observe(
                    duration
                )
            if path not in self.skip_paths:
                access_logger.info(
                    "request",
                    extra={
                        "http_method": scope.get("method"),
                        "http_path": path,
                        "http_status": status_code,
                        "duration_ms": round(duration * 1000, 2),
                    },
                )
            request_id_ctx.reset(token)


def _header(scope: Scope, name: str) -> str | None:
    raw = name.encode()
    for key, value in scope.get("headers", []):
        if key.lower() == raw:
            decoded: str = value.decode("latin-1")
            return decoded
    return None
