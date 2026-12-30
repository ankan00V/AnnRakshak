# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Crash reports from the app itself.

  POST /api/client-errors   {"message", "stack", "component_stack", "route", "build", "lang"}

A screen that throws while it is drawn shows the farmer a card with a way back
(frontend/landing/src/ui/ErrorBoundary.tsx). Until now the only record of it was
the browser console of a phone in a field, so a crash that hit every Tamil
farmer on one screen was found when somebody rang to say so. This is where the
card sends what happened.

Open to signed-out visitors (the sign-in screens can crash too) and so treated
as anonymous, untrusted input: every field is capped, numbers long enough to be
a phone, an Aadhaar or an OTP are blotted out, as are e-mail addresses and the
query part of any URL, and the route is reduced to its shape (/app/problem/:id).
Nothing is stored in the database; the report is a line in the server log,
which is where an operator already looks. Per address it is rate-limited, so a
crash in a render loop, or somebody with a script, cannot fill that log.
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.limits import client_ip, limit

router = APIRouter(prefix="/api", tags=["client-errors"])
log = logging.getLogger("annrakshak.client")

PER_ADDRESS = 10
WINDOW_S = 600

_LONG_NUMBER = re.compile(r"\d[\d\s-]{4,}\d")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_QUERY = re.compile(r"(https?://[^\s?#]+)[?#]\S*")
# Everything that is not printable text: the C0 and C1 controls (a terminal's
# escapes among them), DEL, and every character a log reader takes as the end
# of a line — \n, \r, \v, \f, NEL, and the Unicode line and paragraph
# separators. The endpoint is open to anyone, and a route of
# "/app\n2026-12-22 ERROR ..." used to write a forged line into the log.
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029]")
# The same, but keeping \n: a stack is read frame by frame, and it is logged
# with %r, so its line breaks reach the log as the two characters "\n".
_CONTROL_BUT_NEWLINE = re.compile("[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029]")
_ID_SEGMENT = re.compile(r"/(\d+|[0-9a-f]{8}-[0-9a-f-]{27,})(?=/|$)", re.I)


def scrub(text: str | None, cap: int, lines: bool = False) -> str:
    """Untrusted text, made safe to log and free of anything personal.

    One line, always, unless `lines` — only for a field that is logged with %r,
    which writes a line break as an escape and never as a new log line."""
    if not text:
        return ""
    text = (_CONTROL_BUT_NEWLINE if lines else _CONTROL).sub(" ", text)
    text = _QUERY.sub(r"\1?…", text)
    text = _EMAIL.sub("[email]", text)
    text = _LONG_NUMBER.sub("[number]", text)
    return text[:cap]


def route_shape(route: str | None) -> str:
    """/app/problem/42 → /app/problem/:id. Only the path, never its query."""
    path = (route or "").split("?", 1)[0].split("#", 1)[0]
    return scrub(_ID_SEGMENT.sub("/:id", path), 120) or "/"


class CrashReport(BaseModel):
    message: str = Field("", max_length=2000)
    stack: str = Field("", max_length=8000)
    component_stack: str = Field("", max_length=8000)
    route: str = Field("", max_length=500)
    build: str = Field("", max_length=64)
    lang: str = Field("", max_length=8)


@router.post("/client-errors", status_code=204)
def client_error(report: CrashReport, request: Request) -> Response:
    limit(f"client-error:{client_ip(request)}", PER_ADDRESS, WINDOW_S)
    log.warning(
        "client crash route=%s build=%s lang=%s message=%r stack=%r components=%r",
        route_shape(report.route), scrub(report.build, 64), scrub(report.lang, 8),
        scrub(report.message, 500, lines=True), scrub(report.stack, 2000, lines=True),
        scrub(report.component_stack, 2000, lines=True),
    )
    return Response(status_code=204)
