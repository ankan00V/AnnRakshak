"""Crash reports from the app (app/routers/client_errors.py)."""

import logging

import pytest
from fastapi.testclient import TestClient

from app import cache
from app.main import app
from app.routers.client_errors import PER_ADDRESS, route_shape, scrub


@pytest.fixture()
def client():
    cache._counts.clear()
    with TestClient(app) as c:
        yield c
    cache._counts.clear()


def test_a_crash_is_logged_without_anything_personal(client, caplog):
    """Signed out or in, a crash is recorded — and a phone number, an Aadhaar,
    an e-mail, the query of a link or the id in a route does not go with it."""
    caplog.set_level(logging.WARNING, logger="annrakshak.client")
    r = client.post("/api/client-errors", json={
        "message": "Cannot read 'name' of undefined for 9876543210 ravi@example.com",
        "stack": "TypeError at https://annrakshak.in/app/problem/42?token=abc123#x\n at Result (Result.tsx:10)",
        "component_stack": "\n    at Result\n    at Outlet",
        "route": "/app/problem/42?lang=hi",
        "build": "2026.12.22", "lang": "hi",
    })
    assert r.status_code == 204
    line = "\n".join(rec.getMessage() for rec in caplog.records if rec.name == "annrakshak.client")
    assert "route=/app/problem/:id " in line and "lang=hi" in line and "Cannot read 'name'" in line
    for secret in ("9876543210", "ravi@example.com", "token=abc123", "?lang=hi"):
        assert secret not in line


def test_crash_reports_are_rate_limited_per_address(client):
    """A screen that crashes in a loop, or a script, cannot fill the log."""
    for _ in range(PER_ADDRESS):
        assert client.post("/api/client-errors", json={"message": "x"}).status_code == 204
    r = client.post("/api/client-errors", json={"message": "x"})
    assert r.status_code == 429 and r.headers["Retry-After"]


def test_an_oversized_report_is_refused():
    with TestClient(app) as c:
        cache._counts.clear()
        assert c.post("/api/client-errors", json={"message": "x" * 2001}).status_code == 422
        assert c.post("/api/client-errors", json=["not", "an", "object"]).status_code == 422


def test_scrubbing():
    assert scrub("call 98765 43210 now", 100) == "call [number] now"
    assert scrub("otp 123456", 100) == "otp [number]"
    assert scrub("line 12:34", 100) == "line 12:34"            # a stack position is kept
    assert scrub("a\x00b\x1bc", 100) == "a b c"                  # nothing that rewrites a terminal
    assert scrub("y" * 50, 10) == "y" * 10
    assert route_shape("/officer/cases/7/photos") == "/officer/cases/:id/photos"
    assert route_shape("/app/live/0b6f7a2c-1111-2222-3333-444455556666") == "/app/live/:id"
    assert route_shape("") == "/"
