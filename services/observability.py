"""Low cardinality, per-worker operational telemetry."""

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from urllib.parse import urlsplit

from starlette.datastructures import MutableHeaders

request_id = ContextVar("request_id", default=None)
session_id = ContextVar("session_id", default=None)
turn_id = ContextVar("turn_id", default=None)
logger = logging.getLogger(__name__)
llm_errors = 0
last_ttfb = 0


def validate_origins(origins):
    if not origins:
        raise ValueError("CORS_ORIGINS must contain explicit HTTPS origins")
    for origin in origins:
        url = urlsplit(origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or any(
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in url.hostname.split(".")
            )
            or url.port == 0
            or origin != f"https://{url.hostname}" + (f":{url.port}" if url.port else "")
        ):
            raise ValueError("Invalid production CORS origin")


class ProductionFormatter(logging.Formatter):
    def format(self, record):
        # Avoid interpolating vendor messages, raw URLs, transcripts or credentials.
        return json.dumps(
            dict(
                timestamp=record.created,
                level=record.levelname,
                logger=record.name,
                event=getattr(record, "event", record.funcName),
                request_id=request_id.get(),
                session_id=session_id.get(),
                turn_id=turn_id.get(),
                latency_ms=getattr(record, "latency_ms", None),
                status=getattr(record, "status", None),
                route=getattr(record, "route_template", None),
            )
        )


def configure():
    for name in ("", "uvicorn", "uvicorn.access", "uvicorn.error"):
        for handler in logging.getLogger(name).handlers:
            handler.setFormatter(ProductionFormatter())


class Requests:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        started = time.perf_counter()
        token = request_id.set(uuid.uuid4().hex)
        sid = session_id.set(None)
        status = 500

        async def forward(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id.get()
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = (
                    "default-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; "
                    "script-src 'self' https://cdn.jsdelivr.net 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
                    "connect-src 'self' wss: https://cdn.jsdelivr.net https://storage.googleapis.com; "
                    "img-src 'self' data: blob: https:; media-src 'self' blob: data: https:; worker-src 'self' blob:"
                )
            elif message["type"] == "websocket.accept":
                status = 101
            await send(message)

        try:
            await self.app(scope, receive, forward)
        finally:
            value = scope.get("path_params", {}).get("session_id")
            if value and re.fullmatch(r"[0-9a-fA-F-]{36}", str(value)):
                session_id.set(str(value))
            logger.info(
                "request",
                extra=dict(
                    event=scope["type"],
                    status=status,
                    route_template=getattr(scope.get("route"), "path", None),
                    latency_ms=round((time.perf_counter() - started) * 1000, 2),
                ),
            )
            session_id.reset(sid)
            request_id.reset(token)


def metrics():
    from services.session_manager import session_manager
    from services.liveavatar_service import liveavatar_service

    gauges = dict(
        active_ws_sessions=sum(
            ctx.websocket is not None for ctx in session_manager._sessions.values()
        ),
        liveavatar_active_sessions=sum(
            liveavatar_service.has_active_session(sid) for sid in liveavatar_service._sessions
        ),
        tts_ttfb_ms=last_ttfb,
        llm_errors_total=llm_errors,
    )
    return "".join(
        f"# TYPE {key} {'counter' if key.endswith('_total') else 'gauge'}\n{key} {value}\n"
        for key, value in gauges.items()
    )
