"""How much a request may send, decided before any of it lands on disk.

A photo upload used to be read in capped chunks inside the route — but by then
Starlette's form parser had already written the whole multipart body into a
temporary file, with no cap of its own on file parts. So "max 12 MB" was a
promise kept after the disk was full: one signed-in account, the public demo
included, could stream gigabytes at /diagnose or /voice/stt and fill the
container's temp space before a single line of our code ran. Rate limits did
not help either; they are counted inside the handler, after the parse.

BodyLimit sits in front of every route. It refuses a declared Content-Length
over the route's cap at once, and counts the bytes of a body that does not
declare one (chunked), stopping the read the moment it crosses the line. Either
way the answer is a 413 the app can put in words, and the most a request can
ever spool is its route's cap.
"""

from __future__ import annotations

import re

from fastapi import UploadFile
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

MB = 1024 * 1024

PHOTO_BYTES = 12 * MB
"""The largest photograph a farmer may send: a full-resolution shot from any
phone camera, far more than the model needs."""

AUDIO_BYTES = 5 * MB
"""About thirty seconds of speech in any format a phone records, with room."""

FORM_SLACK = 256 * 1024
"""What a multipart form adds around its file: boundaries, part headers, the
small fields beside the photo (language, note, the phone's own reference)."""

DEFAULT_BYTES = 1 * MB
"""Everything that is not an upload is JSON or a short form. The longest field
the API accepts is a few thousand characters; a megabyte is generous."""

CHUNK_BYTES = 256 * 1024

# Routes that take a file, and what each may send in all. Matched on the path
# alone: the method does not change how big a body is allowed to be.
_UPLOADS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"^/api/farms/\d+/diagnose$"), PHOTO_BYTES + FORM_SLACK),
    (re.compile(r"^/api/followups/\d+$"), PHOTO_BYTES + FORM_SLACK),
    (re.compile(r"^/api/alerts/\d+/outcome$"), PHOTO_BYTES + FORM_SLACK),
    (re.compile(r"^/api/voice/stt$"), AUDIO_BYTES + FORM_SLACK),
)


def cap_for(path: str) -> int:
    """The most a request to this path may send, in bytes."""
    for pattern, cap in _UPLOADS:
        if pattern.match(path):
            return cap
    return DEFAULT_BYTES


def _said(cap: int) -> str:
    return f"too large (max {cap // MB} MB)"


class BodyTooLarge(HTTPException):
    """A Starlette HTTPException on purpose: FastAPI re-raises those from inside
    its body parsing instead of turning them into "error parsing the body", so
    the farmer's screen gets a 413 it can name."""

    def __init__(self, cap: int) -> None:
        super().__init__(413, _said(cap))


class BodyLimit:
    """Pure ASGI, so it sees the body before any parser does (see module doc)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        cap = cap_for(scope.get("path", ""))
        declared = _content_length(scope)
        if declared is not None and declared > cap:
            await _refuse(send, cap)
            return

        seen = 0
        started = False

        async def counted() -> Message:
            nonlocal seen
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > cap:
                    raise BodyTooLarge(cap)
            return message

        async def watched(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, counted, watched)
        except BodyTooLarge:
            # Raised where no handler was listening (something that read the
            # body itself). Answer it here if nothing has been said yet.
            if started:
                raise
            await _refuse(send, cap)


def _content_length(scope: Scope) -> int | None:
    for name, value in scope.get("headers", ()):
        if name == b"content-length":
            try:
                return int(value)
            except ValueError:
                return None
    return None


async def _refuse(send: Send, cap: int) -> None:
    body = ('{"detail":"%s"}' % _said(cap)).encode()
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode()),
                            # The rest of the body is not going to be read.
                            (b"connection", b"close")]})
    await send({"type": "http.response.body", "body": body})


async def read_capped(upload: UploadFile, cap: int, too_big: str | dict[str, str]) -> bytes:
    """Read an upload, refusing it the moment it goes past the cap.

    `await upload.read()` with no argument returns the whole file, so the
    server holds whatever was sent before it can decide it is too big — which
    makes "too large" an answer you have to buy the memory for. Read it a chunk
    at a time instead and stop at the first chunk that crosses the line. The
    middleware above has already capped the request; this caps the file on its
    own, which is the tighter promise. `too_big` is the 413's detail: a
    sentence, or a {code, message} the app can put in the farmer's language."""
    chunks, total = [], 0
    while True:
        chunk = await upload.read(CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > cap:
            raise HTTPException(413, too_big)
        chunks.append(chunk)
    return b"".join(chunks)
