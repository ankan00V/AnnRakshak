# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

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
    latency figure, measured where the work is done (and counted for
    /metrics, app/metrics.py).

Rotation is the container runtime's job (docker-compose.yml caps each
container's log at 5 files of 10 MB): this process writes to stdout and never
to a file of its own, so it cannot fill the disk by itself.

Nothing secret goes in: no body or header is logged, and every line, whoever
writes it and its traceback included, has two things taken out of any address
it quotes (see redact()): the query string, which is where one-click
unsubscribe tokens travel and where the weather services want our API key,
and a secret that is a segment of the path (the SMS provider's callback).
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Mapping
from contextvars import ContextVar
from datetime import UTC, datetime

from app import metrics

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

# A proxy in front may already have named the request (Caddy's {http.request.uuid});
# keeping its name ties its access log to ours. Anything else a caller sends is
# replaced, so a header cannot write arbitrary text into the logs.
_GOOD_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

# Routes whose URL carries a secret as one of its segments. The fixed part is
# kept, so a line still says which route was called; what follows is not.
# One list for the whole server, so a new route of this kind is one line here
# and every log line, whoever writes it, is covered by the same rule.
_SECRET_IN_PATH = (
    # SMS_INBOUND_SECRET, for an SMS provider whose callback cannot send a
    # header (routers/sms.py). Whoever reads it can close a farmer's case.
    re.compile(r"(/api/sms/inbound/)[^/?#\s\"']+"),
    # The same secret, on MSG91's delivery report (routers/sms.report).
    # Whoever reads it can mark any text as never delivered, and send it again.
    re.compile(r"(/api/sms/report/)[^/?#\s\"']+"),
)


# A query string on anything that is written like an address: a "?" with a
# name=value behind it and no space between. Uvicorn's access line carries the
# whole of what was asked for, an unsubscribe token included, and httpx writes
# a line for every call we make, the weather key and a field's position in it.
#
# The whole run is matched first and looked at once. Asking with a lookahead
# whether an "=" follows read the rest of the run again from every "?" in it:
# an address of 64,000 question marks held the event loop, and every farmer's
# request on it, for nine seconds.
_QUERY = re.compile(r"\?[^\s\"'<>]+")

MAX_PATH = 500
"""How much of an address is written down. The longest route the app has is
under a hundred characters, and what a stranger sends may be 64 KB."""


def capped(path: str) -> str:
    """An address as a log line holds it, however long the caller made it.
    Cut before it is redacted: what follows an "=" that was cut off is gone too."""
    return path if len(path) <= MAX_PATH else path[:MAX_PATH] + "..."


def redact(text: str) -> str:
    """The text with every secret path segment and query string replaced by
    [redacted]."""
    for pattern in _SECRET_IN_PATH:
        text = pattern.sub(r"\1[redacted]", text)
    return _QUERY.sub(lambda m: "?[redacted]" if "=" in m.group(0) else m.group(0), text)


def _redact_address(path: str) -> str:
    """An address a caller sent, as a log line holds it: short, and clean."""
    return redact(capped(path))


def _redact_any(value, redact=redact):
    """An argument of a log call, clean. One that is not text is left as it is
    unless its text would have shown something: httpx passes its URL as an
    object, which used to go through untouched."""
    if value is None or isinstance(value, (int, float)):
        return value
    text = str(value)
    clean = redact(text)
    return clean if clean != text or isinstance(value, str) else value


class RedactSecrets(logging.Filter):
    """Takes secret path segments out of a record before anything formats it.

    The message, each of its arguments (uvicorn's access line passes the path
    as one) and a `path` field given as an extra (our own request line) are
    rewritten; a record is never dropped. It sits on the one root handler, so
    it covers every logger that reaches it, and on uvicorn's access logger
    itself, which writes the full path of every request."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn's access line passes the address as the caller sent it.
        clean = _redact_address if record.name == "uvicorn.access" else redact
        record.msg = _redact_any(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_any(a, clean) for a in record.args)
        elif isinstance(record.args, Mapping):
            record.args = {k: _redact_any(v, clean) for k, v in record.args.items()}
        if isinstance(getattr(record, "path", None), str):
            record.path = _redact_address(record.path)
        return True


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
                out[key] = redact(value) if isinstance(value, str) else value
        if record.exc_info:
            # A failed call's error quotes the address it was made to.
            out["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(out, ensure_ascii=False, default=str)


class _WithRequestId(logging.Formatter):
    """The laptop's plain line, with the request id when there is one."""

    def format(self, record: logging.LogRecord) -> str:
        line = redact(super().format(record))   # the traceback, which the filter never sees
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
    handler.addFilter(RedactSecrets())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers[:] = []
        lg.propagate = True


access = logging.getLogger("annrakshak.request")

# Uvicorn's access logger writes every request's full path. A filter on the
# logger runs whatever handler a later configuration gives it, so the path is
# clean even if something replaces the root handler set up above.
logging.getLogger("uvicorn.access").addFilter(RedactSecrets())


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
            seconds = time.perf_counter() - started
            path = _redact_address(scope.get("path", ""))
            method = scope.get("method", "WS")
            # The template that answered (/api/farms/{farm_id}): what the
            # metrics count by, and what a log store groups lines by.
            route = metrics.route_of(scope)
            metrics.request_done(method, route, status, seconds)
            quiet = path in ("/health", "/ready", "/metrics") and status == 200
            access.log(logging.DEBUG if quiet else logging.INFO, "%s %s %s", method, path, status,
                       extra={"method": method, "path": path, "route": route, "status": status,
                              "ms": round(seconds * 1000, 1)})
            request_id.reset(token)
