import re
import time
import uuid

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.utils.logger import get_logger

REQUEST_ID_HEADER = "X-Request-ID"
# Чужой request_id принимаем, только если он похож на идентификатор: не даём писать в лог что угодно
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
# Пробы k8s и прочий шум — только на debug
_QUIET_PATHS = {"/health", "/healthz", "/readyz"}

access_logger = get_logger("access")


def _incoming_request_id(scope: Scope) -> str | None:
    for key, value in scope["headers"]:
        if key == b"x-request-id":
            candidate = value.decode("latin-1")
            return candidate if _REQUEST_ID_RE.match(candidate) else None
    return None


class RequestContextMiddleware:
    """Привязывает request_id к логам запроса, отдаёт его в ответе и пишет access-лог."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        # Каждый запрос uvicorn обрабатывает в своей задаче со своей копией контекста,
        # поэтому чистить в конце не нужно — а так request_id попадёт и в лог необработанной ошибки.
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        status_code = 500
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message).append(REQUEST_ID_HEADER, request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            path = scope["path"]
            log = access_logger.debug if path in _QUIET_PATHS else access_logger.info
            log(
                "Request finished",
                method=scope["method"],
                path=path,
                status_code=status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
