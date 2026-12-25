# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The body cap holds before anything is parsed or spooled (app.bodylimit)."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import bodylimit, cache
from app.bodylimit import BodyLimit, cap_for
from app.main import app as real_app


@pytest.fixture()
def client():
    cache._counts.clear()
    with TestClient(real_app) as c:
        yield c


def _run(app, chunks: list[bytes], headers: list[tuple[bytes, bytes]], path: str):
    """Drive an ASGI app by hand: the body arrives in these chunks. Returns the
    response status and how many body bytes the app behind ever received."""
    pending = list(chunks)
    sent: list[dict] = []

    async def receive():
        if pending:
            body = pending.pop(0)
            return {"type": "http.request", "body": body, "more_body": bool(pending)}
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": path, "headers": headers}
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    return status


def _reader():
    """An app that reads its whole body, the way Starlette's form parser
    spools a file part, and counts what it got."""
    got = {"bytes": 0}

    async def app(scope, receive, send):
        while True:
            m = await receive()
            got["bytes"] += len(m.get("body", b""))
            if not m.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return app, got


def test_a_declared_length_over_the_cap_is_refused_before_a_byte_is_read():
    inner, got = _reader()
    big = str(bodylimit.PHOTO_BYTES * 10).encode()
    status = _run(BodyLimit(inner), [b"x" * 10], [(b"content-length", big)], "/api/farms/1/diagnose")
    assert status == 413
    assert got["bytes"] == 0


def test_a_chunked_body_is_stopped_where_it_crosses_the_cap():
    """No Content-Length: the bytes are counted as they arrive, and the app
    behind never receives more than the cap plus the chunk that crossed it."""
    inner, got = _reader()
    chunk = b"x" * (256 * 1024)
    cap = cap_for("/api/voice/stt")
    many = [chunk] * (cap // len(chunk) + 40)   # ten megabytes more than allowed
    status = _run(BodyLimit(inner), many, [], "/api/voice/stt")
    assert status == 413
    assert got["bytes"] <= cap


def test_a_body_inside_the_cap_passes_untouched():
    inner, got = _reader()
    status = _run(BodyLimit(inner), [b"y" * 1000, b"y" * 1000], [], "/api/farms/3/diagnose")
    assert status == 200
    assert got["bytes"] == 2000


def test_each_upload_route_has_its_own_cap_and_everything_else_a_small_one():
    assert cap_for("/api/farms/12/diagnose") > bodylimit.PHOTO_BYTES
    assert cap_for("/api/followups/4") > bodylimit.PHOTO_BYTES
    assert cap_for("/api/alerts/9/outcome") > bodylimit.PHOTO_BYTES
    assert bodylimit.AUDIO_BYTES < cap_for("/api/voice/stt") < bodylimit.PHOTO_BYTES
    assert cap_for("/api/krishi/ask") == bodylimit.DEFAULT_BYTES
    assert cap_for("/api/farms/12/diagnose/extra") == bodylimit.DEFAULT_BYTES


def test_the_running_app_answers_an_oversized_upload_with_413(client):
    """Through the real middleware stack: a multipart photo past the cap is a
    413 the screen can name, not a 400 'error parsing the body'."""
    big = b"\xff\xd8" + b"\0" * (bodylimit.PHOTO_BYTES + bodylimit.FORM_SLACK)
    r = client.post("/api/farms/1/diagnose", files={"image": ("big.jpg", big, "image/jpeg")},
                    data={"lang": "en"})
    assert r.status_code == 413
    assert "too large" in r.json()["detail"]


def test_a_json_route_refuses_a_megabyte_body(client):
    r = client.post("/api/krishi/ask", content=b"{" + b" " * (2 * 1024 * 1024) + b"}",
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_speech_is_capped_while_it_is_read(client, monkeypatch):
    """/voice/stt used to read the whole recording into memory, then measure it."""
    from app import voice

    monkeypatch.setattr(bodylimit, "AUDIO_BYTES", 64 * 1024)
    monkeypatch.setattr(voice, "stt", lambda *a, **k: {"text": "should not get here"})
    r = client.post("/api/voice/stt", files={"audio": ("a.webm", b"\0" * (200 * 1024), "audio/webm")})
    assert r.status_code == 413
    assert "30 seconds" in r.json()["detail"]


# --- and how long it may take ---------------------------------------------------

def _drip(app, path: str, *, every: float, forever: bool = True):
    """A sender that lets one byte go `every` seconds and never says it is done."""
    sent: list[dict] = []

    async def receive():
        await asyncio.sleep(every)
        return {"type": "http.request", "body": b"x", "more_body": forever}

    async def send(message):
        sent.append(message)

    async def drive():
        scope = {"type": "http", "method": "POST", "path": path, "headers": []}
        await asyncio.wait_for(app(scope, receive, send), 5)    # without a deadline: never

    asyncio.run(drive())
    return sent


def test_a_body_that_trickles_in_is_given_up_at_its_deadline(monkeypatch):
    monkeypatch.setattr(bodylimit, "UPLOAD_SECONDS", 0.2)
    inner, got = _reader()
    start = _drip(BodyLimit(inner), "/api/farms/1/diagnose", every=0.01)[0]
    assert start["status"] == 408
    assert (b"connection", b"close") in start["headers"]        # or it goes on dripping into the next request
    assert got["bytes"] > 1


def test_a_body_that_goes_silent_is_given_up_sooner(monkeypatch):
    monkeypatch.setattr(bodylimit, "QUIET_SECONDS", 0.05)
    inner, _ = _reader()
    assert _drip(BodyLimit(inner), "/api/farms/1/diagnose", every=60)[0]["status"] == 408


def test_an_upload_has_minutes_and_everything_else_less():
    assert bodylimit.seconds_for("/api/farms/12/diagnose") == bodylimit.UPLOAD_SECONDS
    assert bodylimit.seconds_for("/api/voice/stt") == bodylimit.UPLOAD_SECONDS
    assert bodylimit.seconds_for("/api/krishi/ask") == bodylimit.DEFAULT_SECONDS < bodylimit.UPLOAD_SECONDS


def test_a_stream_that_waits_for_the_caller_to_leave_has_no_clock(monkeypatch):
    """What cut the alert stream when the proxy did this for every request."""
    for name in ("UPLOAD_SECONDS", "DEFAULT_SECONDS", "QUIET_SECONDS"):
        monkeypatch.setattr(bodylimit, name, 0.05)
    messages = [{"type": "http.request", "body": b"", "more_body": False}]
    heard = []

    async def stream(scope, receive, send):
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        heard.append((await receive())["type"])

    async def receive():
        if messages:
            return messages.pop()
        await asyncio.sleep(0.3)        # long past every limit above
        heard.append("left on their own")
        return {"type": "http.disconnect"}

    async def send(message):
        pass

    asyncio.run(BodyLimit(stream)({"type": "http", "method": "GET", "path": "/api/farms/1/events", "headers": []},
                                  receive, send))
    assert heard == ["left on their own", "http.disconnect"]


def test_the_running_app_answers_a_slow_upload_with_408(monkeypatch):
    """Through the real stack: FastAPI turns anything else raised while it
    reads a form into a 400, which the outbox would throw the photograph away for."""
    monkeypatch.setattr(bodylimit, "QUIET_SECONDS", 0.05)
    sent = []

    async def receive():
        await asyncio.sleep(60)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "POST", "path": "/api/voice/stt", "raw_path": b"/api/voice/stt",
             "query_string": b"", "root_path": "", "scheme": "http", "http_version": "1.1",
             "client": ("127.0.0.1", 1), "server": ("localhost", 80), "app": real_app,
             "headers": [(b"host", b"localhost"), (b"content-type", b"multipart/form-data; boundary=x")]}
    asyncio.run(asyncio.wait_for(real_app(scope, receive, send), 5))
    start = sent[0]
    assert start["status"] == 408
    assert (b"connection", b"close") in [(k.lower(), v) for k, v in start["headers"]]
