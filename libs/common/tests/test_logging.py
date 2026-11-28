import json
import logging

from seatsurge_common.logging import JsonFormatter, request_id_ctx


def _record(msg: str, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("test.logger", logging.INFO, __file__, 1, msg, None, None)
    record.__dict__.update(extra)
    return record


def test_formats_single_line_json_with_context() -> None:
    token = request_id_ctx.set("req-123")
    try:
        line = JsonFormatter("hello", "local").format(_record("did a thing", user_id="u1"))
    finally:
        request_id_ctx.reset(token)

    assert "\n" not in line
    payload = json.loads(line)
    assert payload["message"] == "did a thing"
    assert payload["level"] == "INFO"
    assert payload["service"] == "hello"
    assert payload["environment"] == "local"
    assert payload["request_id"] == "req-123"
    assert payload["user_id"] == "u1"
    assert {"timestamp", "trace_id", "span_id", "logger"} <= payload.keys()


def test_request_id_is_null_outside_a_request() -> None:
    payload = json.loads(JsonFormatter("hello", "local").format(_record("startup")))
    assert payload["request_id"] is None


def test_includes_exception_text() -> None:
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())

    payload = json.loads(JsonFormatter("hello", "local").format(record))
    assert "ValueError: boom" in payload["exception"]
