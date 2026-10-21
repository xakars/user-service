import io
import json

import structlog

from app.config import get_settings
from app.utils.logger import get_logger, setup_logging

settings = get_settings()


def test_json_logging_output(monkeypatch, capsys):
    monkeypatch.setenv("ENV", "production")
    setup_logging(json_format=True)
    logger = get_logger("test_logger")

    logger.info("test_event", custom_key="custom_value")

    captured = capsys.readouterr()
    log_line = captured.out.strip()
    log_data = json.loads(log_line)

    assert log_data["event"] == "test_event"
    assert log_data["level"] == "info"
    assert log_data["service"] == settings.SERVICE_NAME
    assert log_data["custom_key"] == "custom_value"
    assert "timestamp" in log_data


def test_contextvars_integration(monkeypatch, capsys):
    monkeypatch.setenv("ENV", "production")
    get_settings.cache_clear()

    setup_logging(json_format=True)
    logger = get_logger("ctx_test")

    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id="abc-123-xyz")

    try:
        logger.info("request_handled")
    finally:
        structlog.contextvars.clear_contextvars()

    captured = capsys.readouterr()
    log_line = captured.out.strip()
    log_data = json.loads(log_line.split("\n")[-1])

    assert log_data["event"] == "request_handled"
    assert log_data["request_id"] == "abc-123-xyz"


def test_structlog_json_output(monkeypatch):
    stream = io.StringIO()

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.PrintLoggerFactory(stream),
        cache_logger_on_first_use=False,
    )

    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(request_id="test-123")

    logger = structlog.get_logger("test_logger")
    logger.info("Test message", user_id=42)

    output = stream.getvalue().strip()
    log_data = json.loads(output)

    assert log_data["level"] == "info"
    assert log_data["event"] == "Test message"
    assert log_data["request_id"] == "test-123"
    assert log_data["user_id"] == 42
    assert "timestamp" in log_data
