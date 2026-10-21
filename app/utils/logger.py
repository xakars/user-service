import logging
import sys
from typing import Any

import orjson
import structlog

from app.config import get_settings

settings = get_settings()


def _orjson_dumps(data: Any, *args: Any, **kwargs: Any) -> str:
    return orjson.dumps(
        data,
        option=orjson.OPT_UTC_Z | orjson.OPT_NON_STR_KEYS,
    ).decode("utf-8")


def setup_logging(json_format: bool = True) -> None:
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    # Базовые процессоры для всех режимов
    shared_processors: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.UnicodeDecoder(),
        structlog.processors.format_exc_info,
    ]

    if json_format:
        callsite_adder = structlog.processors.CallsiteParameterAdder(
            [
                structlog.processors.CallsiteParameter.FUNC_NAME,
                structlog.processors.CallsiteParameter.LINENO,
            ],
        )

        def conditional_callsite(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
            if method_name in {"warning", "error", "critical", "exception"}:
                return callsite_adder(logger, method_name, event_dict)
            return event_dict

        processors: list[Any] = [
            *shared_processors,
            conditional_callsite,
            lambda _, __, ed: {**ed, "service": settings.SERVICE_NAME},
            structlog.processors.JSONRenderer(serializer=_orjson_dumps),
        ]
    else:
        processors = [
            *shared_processors,
            structlog.dev.ConsoleRenderer(colors=True),
        ]

    structlog.configure(
        processors=processors,
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setLevel(log_level)

    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(log_level)

    for name in ("uvicorn", "uvicorn.access", "fastapi"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)


setup_logging(json_format=settings.APP_ENV != "development")

logger = get_logger(settings.SERVICE_NAME)
