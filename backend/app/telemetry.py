"""Structured review diagnostics. Never serialize request bodies, model text or exceptions."""

import json
import logging
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

import httpx
from starlette.datastructures import MutableHeaders

logger = logging.getLogger("copilot.trace")
logger.setLevel(logging.INFO)
if not logger.hasHandlers():
    logger.addHandler(logging.StreamHandler())

_context = ContextVar("review_context", default={})


def trace_id():
    return _context.get().get("trace_id") or uuid4().hex


@contextmanager
def bind(**fields):
    token = _context.set(_context.get() | fields)
    try:
        yield
    finally:
        _context.reset(token)


def elapsed(start):
    return round((perf_counter() - start) * 1000, 3)


def record(event, **fields):
    context = _context.get()
    if "trace_id" not in context:
        return
    # Callers supply only server IDs, fixed labels and numeric measurements.
    row = {"ts": datetime.now(UTC).isoformat(), "event": event, **context, **fields}
    logger.info(json.dumps(row, ensure_ascii=False, separators=(",", ":")))


@contextmanager
def timed(event, **fields):
    start = perf_counter()
    try:
        yield fields
    except BaseException as exc:
        fields["error_type"] = type(exc).__name__
        fields["status"] = "error"
        if isinstance(exc, httpx.HTTPStatusError):
            fields["status_code"] = exc.response.status_code
        raise
    finally:
        fields[event + "_ms"] = elapsed(start)
        record(event, **fields)


class TraceMiddleware:
    """ASGI passthrough, including SSE. Use server-issued IDs and templated routes only."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        runner = getattr(scope["app"].state, "runner", None)
        path = scope["path"]
        jid = path.removeprefix("/api/reviews/").split("/", 1)[0]
        known = runner.trace_for(jid) if runner and path.startswith("/api/reviews/") else None
        trace = known or uuid4().hex
        with bind(trace_id=trace), timed("http") as stats:
            if known:
                stats["job_id"] = jid

            async def respond(message):
                if message["type"] == "http.response.start":
                    MutableHeaders(scope=message)["X-Trace-ID"] = trace
                    stats["status_code"] = message["status"]
                await send(message)

            try:
                await self.app(scope, receive, respond)
            finally:
                stats["route"] = getattr(scope.get("route"), "path", "unmatched")
