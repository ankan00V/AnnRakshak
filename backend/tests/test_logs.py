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
