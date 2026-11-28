import io
import json
import logging

import pytest
import structlog
from opentelemetry.sdk.trace import TracerProvider

from app.config import get_settings
from app.utils.logger import get_logger, setup_logging

settings = get_settings()


@pytest.fixture
def log_stream():
    stream = io.StringIO()
    setup_logging(json_format=True, stream=stream)
    structlog.contextvars.clear_contextvars()
    yield stream
    structlog.contextvars.clear_contextvars()
    setup_logging(json_format=settings.APP_ENV != "development")


def _records(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def test_json_logging_output(log_stream):
    get_logger("test_logger").info("test_event", custom_key="custom_value")

    [record] = _records(log_stream)
    assert record["event"] == "test_event"
    assert record["level"] == "info"
    assert record["logger"] == "test_logger"
    assert record["service"] == settings.SERVICE_NAME
    assert record["custom_key"] == "custom_value"
    assert "timestamp" in record
    assert "func_name" not in record


def test_warning_has_callsite(log_stream):
    get_logger("test_logger").warning("something_odd")

    [record] = _records(log_stream)
    assert record["func_name"] == "test_warning_has_callsite"
    assert isinstance(record["lineno"], int)


def test_contextvars_integration(log_stream):
    structlog.contextvars.bind_contextvars(request_id="abc-123-xyz")
    get_logger("ctx_test").info("request_handled")

    [record] = _records(log_stream)
    assert record["request_id"] == "abc-123-xyz"


def test_trace_context_in_logs(log_stream):
    tracer = TracerProvider().get_tracer(__name__)
    with tracer.start_as_current_span("op") as span:
        get_logger("trace_test").info("in_span")
        ctx = span.get_span_context()
    get_logger("trace_test").info("outside_span")

    in_span, outside = _records(log_stream)
    assert in_span["trace_id"] == format(ctx.trace_id, "032x")
    assert in_span["span_id"] == format(ctx.span_id, "016x")
    assert "trace_id" not in outside


def test_log_file_is_json_with_console_stdout(tmp_path):
    log_file = tmp_path / "logs" / "service.log"
    console = io.StringIO()
    setup_logging(json_format=False, stream=console, log_file=str(log_file))
    try:
        get_logger("file_test").info("to_file", key="value")
        logging.getLogger("some.stdlib.module").warning("stdlib to file")
    finally:
        setup_logging(json_format=settings.APP_ENV != "development")

    first, second = _records(io.StringIO(log_file.read_text()))
    assert first["event"] == "to_file"
    assert first["key"] == "value"
    assert first["service"] == settings.SERVICE_NAME
    assert second["event"] == "stdlib to file"
    assert second["func_name"] == "test_log_file_is_json_with_console_stdout"
    # в консоли остаётся человекочитаемый вывод, не JSON
    assert "to_file" in console.getvalue()
    assert not console.getvalue().lstrip().startswith("{")


def test_stdlib_records_are_json(log_stream):
    """Записи через logging.getLogger (uvicorn, sqlalchemy, свои модули) тоже идут в JSON."""
    structlog.contextvars.bind_contextvars(request_id="from-ctx")
    stdlib_logger = logging.getLogger("some.stdlib.module")
    stdlib_logger.warning("Org %s not synced", "org-1", extra={"organization_id": "org-1"})

    [record] = _records(log_stream)
    assert record["event"] == "Org org-1 not synced"
    assert record["level"] == "warning"
    assert record["logger"] == "some.stdlib.module"
    assert record["organization_id"] == "org-1"
    assert record["request_id"] == "from-ctx"
    assert record["service"] == settings.SERVICE_NAME
    assert record["func_name"] == "test_stdlib_records_are_json"


def test_exception_is_rendered(log_stream):
    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("test_logger").exception("failed")
        logging.getLogger("stdlib").exception("failed too")

    structlog_record, stdlib_record = _records(log_stream)
    assert "ValueError: boom" in structlog_record["exception"]
    assert "ValueError: boom" in stdlib_record["exception"]


@pytest.mark.anyio
async def test_request_id_generated(client, log_stream):
    response = await client.get("/users/me")

    request_id = response.headers["X-Request-ID"]
    assert len(request_id) == 32
    [access] = [r for r in _records(log_stream) if r["logger"] == "access"]
    assert access["request_id"] == request_id
    assert access["method"] == "GET"
    assert access["path"] == "/users/me"
    assert access["status_code"] == response.status_code
    assert access["duration_ms"] >= 0


@pytest.mark.anyio
async def test_health_probe_is_not_logged_at_info(client, log_stream):
    response = await client.get("/health")

    assert "X-Request-ID" in response.headers
    assert not [r for r in _records(log_stream) if r["logger"] == "access"]


@pytest.mark.anyio
async def test_incoming_request_id_is_propagated(client, log_stream):
    response = await client.get("/users/me", headers={"X-Request-ID": "front-req.42"})

    assert response.headers["X-Request-ID"] == "front-req.42"
    access = [r for r in _records(log_stream) if r["logger"] == "access"]
    assert access[-1]["request_id"] == "front-req.42"
    assert access[-1]["status_code"] == response.status_code


@pytest.mark.anyio
async def test_suspicious_incoming_request_id_is_replaced(client):
    response = await client.get("/health", headers={"X-Request-ID": "bad id\nwith newline"})

    assert response.headers["X-Request-ID"] != "bad id\nwith newline"
    assert len(response.headers["X-Request-ID"]) == 32
