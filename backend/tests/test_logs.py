"""The server's own log: one parseable line per event, tied to the request.

A pilot is run from these lines. Plain text with no request id could not say
which of a night's errors belonged to one farmer's failed photo, or how long a
diagnosis took; and an unrotated log eventually filled the host's disk.
"""

from __future__ import annotations

import io
import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient

from app import logs
from app.main import app


@pytest.fixture()
def client():
    with TestClient(app) as c:
        yield c


def _json_line(record_args: dict, rid: str | None = None, exc=None) -> dict:
    record = logging.LogRecord("annrakshak.test", logging.WARNING, __file__, 1, "photo %s failed",
                               ("abc",), exc)
    record.__dict__.update(record_args)
    token = logs.request_id.set(rid)
    try:
        return json.loads(logs.JsonFormatter().format(record))
    finally:
        logs.request_id.reset(token)


def test_a_line_is_one_json_object_a_log_store_can_read():
    line = _json_line({"farm_id": 42}, rid="r-12345678")
    assert line["msg"] == "photo abc failed" and line["level"] == "WARNING"
    assert line["logger"] == "annrakshak.test" and line["at"].endswith("+00:00")
    assert line["request_id"] == "r-12345678" and line["farm_id"] == 42


def test_a_traceback_stays_inside_its_line():
    try:
        raise ValueError("bad jpeg")
    except ValueError:
        line = _json_line({}, exc=sys.exc_info())
    assert "ValueError: bad jpeg" in line["exc"]


def test_every_response_names_its_request(client):
    r = client.get("/health")
    rid = r.headers["x-request-id"]
    assert len(rid) == 32 and client.get("/health").headers["x-request-id"] != rid


def test_the_proxy_s_name_for_a_request_is_kept(client):
    """Caddy's access log and ours then agree on which request it was."""
    assert client.get("/health", headers={"X-Request-ID": "caddy-0f9e8d7c"}).headers["x-request-id"] == \
        "caddy-0f9e8d7c"


@pytest.mark.parametrize("given", ["short", "x" * 65, "evil id\nforged line", "a;b=c<script>"])
def test_a_caller_cannot_write_into_the_log_through_the_header(client, given):
    rid = client.get("/health", headers={"X-Request-ID": given}).headers["x-request-id"]
    assert rid != given and len(rid) == 32


def test_each_request_is_one_line_with_its_status_and_time(client, caplog):
    caplog.set_level(logging.INFO, logger="annrakshak.request")
    r = client.get("/api/does-not-exist?token=SECRET-UNSUBSCRIBE")
    lines = [rec for rec in caplog.records if rec.name == "annrakshak.request"]
    assert len(lines) == 1
    rec = lines[0]
    assert (rec.method, rec.path, rec.status) == ("GET", "/api/does-not-exist", 404)
    assert rec.ms >= 0 and "SECRET" not in rec.getMessage() and "SECRET" not in rec.path
    assert r.headers["x-request-id"]


def test_the_health_probe_does_not_bury_the_farmers_requests(client, caplog):
    caplog.set_level(logging.INFO, logger="annrakshak.request")
    client.get("/health")
    assert not [rec for rec in caplog.records if rec.name == "annrakshak.request"]


def test_uvicorn_writes_in_the_same_format():
    """Uvicorn sets up its own text handlers before importing the app."""
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    uv = logging.getLogger("uvicorn.error")
    uv_saved = (uv.handlers[:], uv.propagate)
    stream = io.StringIO()
    try:
        uv.handlers[:] = [logging.StreamHandler(io.StringIO())]
        uv.propagate = False
        logs.configure("json")
        root.handlers[0].setStream(stream)
        uv.info("Application startup complete.")
        assert json.loads(stream.getvalue().strip())["logger"] == "uvicorn.error"
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])
        uv.handlers[:], uv.propagate = uv_saved


# --- a secret that travels in the path never reaches a log line ---------------

PATH_SECRET = "s3cr3t-callback-0123456789"


def test_the_request_line_does_not_carry_a_secret_in_the_path(client, caplog):
    """The SMS provider that cannot send a header puts the shared secret in the
    callback URL. Our own one-line-per-request wrote that URL as it came, in
    the message and in the path field, so anyone with the logs could replay a
    farmer's reply."""
    caplog.set_level(logging.INFO, logger="annrakshak.request")
    client.post(f"/api/sms/inbound/{PATH_SECRET}", data={"sender": "9876543210", "message": "1"})
    rec = next(r for r in caplog.records if r.name == "annrakshak.request")
    assert PATH_SECRET not in rec.getMessage() and PATH_SECRET not in rec.path
    assert rec.path == "/api/sms/inbound/[redacted]"


def test_no_line_through_the_server_s_handler_carries_it_whoever_wrote_it():
    """uvicorn's access line, our request line, or any other logger quoting a
    URL: the root handler takes the segment out of each, as JSON and as text."""
    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    try:
        for fmt in ("json", "text"):
            stream = io.StringIO()
            logs.configure(fmt)
            root.handlers[0].setStream(stream)
            logging.getLogger("uvicorn.access").info(
                '%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "POST", f"/api/sms/inbound/{PATH_SECRET}", "1.1", 200)
            logging.getLogger("annrakshak.request").info(
                "%s %s %s", "POST", f"/api/sms/inbound/{PATH_SECRET}", 200,
                extra={"path": f"/api/sms/inbound/{PATH_SECRET}"})
            logging.getLogger("annrakshak.other").warning(f"retrying /api/sms/inbound/{PATH_SECRET}?x=1")
            logging.getLogger("annrakshak.other").warning("callback %(url)s",
                                                          {"url": f"/api/sms/inbound/{PATH_SECRET}"})
            out = stream.getvalue()
            assert out.count("/api/sms/inbound/[redacted]") >= 4, out
            assert PATH_SECRET not in out, f"{fmt}: {out}"
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])


def test_no_line_carries_a_query_string_whoever_wrote_it():
    """Uvicorn's access line has the whole address, and the unsubscribe link in
    every email carries its token there. httpx writes a line for each call we
    make: the weather key and the field's position, at INFO, all day. And a
    call that fails quotes the address again in its traceback."""
    import httpx

    root = logging.getLogger()
    saved = (root.handlers[:], root.level)
    owm = httpx.URL("https://api.openweathermap.org/data/2.5/weather", params={"lat": 21.17, "appid": PATH_SECRET})
    try:
        for fmt in ("json", "text"):
            stream = io.StringIO()
            logs.configure(fmt)
            root.handlers[0].setStream(stream)
            logging.getLogger("uvicorn.access").info(
                '%s - "%s %s HTTP/%s" %d', "1.2.3.4:5", "GET", f"/api/email/unsubscribe?token={PATH_SECRET}", "1.1", 200)
            logging.getLogger("httpx").info('HTTP Request: %s %s "%s %d %s"', "GET", owm, "HTTP/1.1", 200, "OK")
            try:
                httpx.Response(401, request=httpx.Request("GET", owm)).raise_for_status()
            except httpx.HTTPStatusError:
                logging.getLogger("annrakshak.weather").exception("forecast failed")
            out = stream.getvalue()
            assert PATH_SECRET not in out and "21.17" not in out, f"{fmt}: {out}"
            assert "/api/email/unsubscribe?[redacted]" in out and "/data/2.5/weather?[redacted]" in out
            assert "HTTPStatusError" in out                       # the rest of the traceback is there to read
    finally:
        root.handlers[:] = saved[0]
        root.setLevel(saved[1])


def test_redaction_leaves_every_other_path_alone():
    assert logs.redact("/api/sms/inbound") == "/api/sms/inbound"
    assert logs.redact("/api/farms/12/cases") == "/api/farms/12/cases"
    assert logs.redact(f"POST /api/sms/inbound/{PATH_SECRET} 200") == "POST /api/sms/inbound/[redacted] 200"
    assert logs.redact("did it work? yes") == "did it work? yes"
