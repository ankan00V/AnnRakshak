"""What the server writes about itself, in a form a pilot can be run from.

Plain lines were fine on a laptop. On a server they could not answer the
questions a district pilot asks: did that farmer's photo fail, and why; how
long is a diagnosis taking this week; which of the night's errors belong to
the same request. So, in production:

  * one JSON object per line (ANNRAKSHAK_LOG_FORMAT=json, the default there),
    which any log store parses without a pattern written for it;
  * a request id on every line written while a request is being served, the
    same id returned to the caller in X-Request-ID, so a farmer's screenshot
    of an error leads to the lines behind it;
  * one line per request with its status and how long it took, which is the
    latency figure, measured where the work is done.

Rotation is the container runtime's job (docker-compose.yml caps each
container's log at 5 files of 10 MB): this process writes to stdout and never
to a file of its own, so it cannot fill the disk by itself.

Nothing secret goes in: the path is logged without its query string, which is
where one-click unsubscribe tokens travel, and no body or header is logged.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# A proxy in front may already have named the request (Caddy's {http.request.uuid});
# keeping its name ties its access log to ours. Anything else a caller sends is
# replaced, so a header cannot write arbitrary text into the logs.
_GOOD_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

_STANDARD = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """One JSON object per record: time (UTC, with its offset, as log stores
    expect), level, logger, message, the request it belongs to, and any extra
    fields the call passed."""

    def format(self, record: logging.LogRecord) -> str:
        out = {
            "at": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        rid = getattr(record, "request_id", None) or request_id.get()
        if rid:
            out["request_id"] = rid
        for key, value in record.__dict__.items():
            if key not in _STANDARD and key not in out and not key.startswith("_"):
                out[key] = value
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


class _WithRequestId(logging.Formatter):
    """The laptop's plain line, with the request id when there is one."""

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        rid = request_id.get()
        return f"{line}  [{rid}]" if rid else line


def configure(fmt: str, level: str = "INFO") -> None:
    """Point every logger, uvicorn's included, at one stdout handler.

    Uvicorn installs its own text handlers before it imports the app; they are
    taken off here so its lines come out in the same format as ours rather
    than as a second, unparseable stream beside them."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if fmt == "json" else
                         _WithRequestId("%(asctime)s %(levelname)-8s %(name)s  %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True


access = logging.getLogger("annrakshak.request")


class RequestLog:
    """ASGI middleware: names each request, says how it ended and how long it took."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        given = next((v.decode("latin-1") for k, v in scope.get("headers", []) if k == b"x-request-id"), "")
        rid = given if _GOOD_ID.match(given) else uuid.uuid4().hex
        token = request_id.set(rid)
        started, status = time.perf_counter(), None

        async def send_with_id(message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                message["headers"] = [*message["headers"], (b"x-request-id", rid.encode())]
            elif message["type"] == "websocket.accept":
                status = 101
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            status = 500
            raise
        finally:
            # The container's health probe asks every thirty seconds; a line
            # for each would bury the requests farmers made.
            quiet = scope.get("path") in ("/health", "/ready") and status == 200
            access.log(logging.DEBUG if quiet else logging.INFO, "%s %s %s", scope.get("method", "WS"), scope.get("path", ""), status,
                        extra={"method": scope.get("method", "WS"), "path": scope.get("path", ""),
                               "status": status, "ms": round((time.perf_counter() - started) * 1000, 1)})
            request_id.reset(token)
