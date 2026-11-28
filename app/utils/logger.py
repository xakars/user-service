import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import IO, Any

import orjson
import structlog
from opentelemetry import trace

from app.config import get_settings

settings = get_settings()


def _orjson_dumps(data: Any, *args: Any, **kwargs: Any) -> str:
    return orjson.dumps(
        data,
        default=str,
        option=orjson.OPT_UTC_Z | orjson.OPT_NON_STR_KEYS,
    ).decode("utf-8")


_callsite_adder = structlog.processors.CallsiteParameterAdder(
    [
        structlog.processors.CallsiteParameter.FUNC_NAME,
        structlog.processors.CallsiteParameter.LINENO,
    ],
    # иначе местом вызова считается _conditional_callsite из этого модуля
    additional_ignores=[__name__],
)


def _conditional_callsite(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    if method_name in {"warning", "error", "critical", "exception"}:
        return _callsite_adder(logger, method_name, event_dict)
    return event_dict


def _add_service(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    event_dict["service"] = settings.SERVICE_NAME
    return event_dict


def _drop_color_message(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    # uvicorn дублирует сообщение с ANSI-цветами в extra
    event_dict.pop("color_message", None)
    return event_dict


def _add_trace_context(logger: Any, method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    # связка логов с трейсами в Grafana; вне спана (или без трейсинга) ничего не добавляем
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event_dict["trace_id"] = format(ctx.trace_id, "032x")
        event_dict["span_id"] = format(ctx.span_id, "016x")
    return event_dict


def setup_logging(
    json_format: bool = True,
    stream: IO[str] | None = None,
    log_file: str | None = None,
) -> None:
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)

    # Общие процессоры: и для structlog-логгеров, и для записей stdlib
    # (uvicorn, sqlalchemy, httpx, модули с logging.getLogger).
    shared_processors: list[structlog.typing.Processor] = [
        structlog.contextvars.merge_contextvars,
        _add_trace_context,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.ExtraAdder(),
        _drop_color_message,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.UnicodeDecoder(),
    ]

    # Файл всегда в JSON: его читает Alloy, даже когда в консоли цветной вывод
    if json_format or log_file:
        shared_processors.append(_conditional_callsite)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    def _formatter(*renderer_chain: structlog.typing.Processor) -> logging.Formatter:
        return structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared_processors,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                *renderer_chain,
            ],
        )

    json_formatter = _formatter(
        _add_service,
        structlog.processors.format_exc_info,
        structlog.processors.JSONRenderer(serializer=_orjson_dumps),
    )

    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setLevel(log_level)
    handler.setFormatter(json_formatter if json_format else _formatter(structlog.dev.ConsoleRenderer(colors=True)))
    handlers: list[logging.Handler] = [handler]

    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8")
        file_handler.setLevel(log_level)
        file_handler.setFormatter(json_formatter)
        handlers.append(file_handler)

    root_logger = logging.getLogger()
    # повторная настройка (тесты) не должна оставлять открытые файлы
    for old in root_logger.handlers:
        old.close()
    root_logger.handlers = handlers
    root_logger.setLevel(log_level)

    for name in ("uvicorn", "uvicorn.error", "fastapi"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True

    # Access-лог пишет RequestContextMiddleware: с request_id и длительностью
    access_logger = logging.getLogger("uvicorn.access")
    access_logger.handlers = []
    access_logger.propagate = False
    access_logger.disabled = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)


setup_logging(json_format=settings.APP_ENV != "development", log_file=settings.LOG_FILE)

logger = get_logger(settings.SERVICE_NAME)
