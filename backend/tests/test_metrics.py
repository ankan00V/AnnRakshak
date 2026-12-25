# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""/metrics: the numbers a pilot is run from.

Logs could say what happened to one request but not how the service was doing:
how long diagnoses take, whether the watcher's last sweep went through and
when, how many messages to farmers failed. A watcher that had stopped looked
exactly like a quiet week.
"""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app import main, metrics, watch


@pytest.fixture()
def client():
    with TestClient(main.app) as c:
        yield c


def _value(text: str, name: str, **labels) -> float | None:
    """The sample `name{labels}` in an exposition, ignoring label order."""
    for line in text.splitlines():
        if line.startswith("#") or not line.startswith(name):
            continue
        m = re.match(r"^([a-z_]+)(\{(.*)\})? (\S+)$", line)
        if not m or m.group(1) != name:
            continue
        got = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m.group(3) or ""))
        if got == {k: str(v) for k, v in labels.items()}:
            return float(m.group(4))
    return None


def test_a_request_is_counted_by_its_route_template_not_its_address(client):
    before = _value(client.get("/metrics").text, "annrakshak_http_requests_total",
                    method="GET", route="/media/{name}", status=404) or 0
    client.get("/media/0123456789abcdef0123456789abcdef.jpg")
    text = client.get("/metrics").text
    assert _value(text, "annrakshak_http_requests_total", method="GET", route="/media/{name}", status=404) == before + 1
    assert "0123456789abcdef" not in text, "an address became a label"
    assert _value(text, "annrakshak_http_request_duration_seconds_count", route="/media/{name}") >= 1


def test_a_secret_in_a_path_never_becomes_a_label(client):
    client.post("/api/sms/inbound/a-callback-secret-9876", data={"sender": "9876543210", "message": "1"})
    text = client.get("/metrics").text
    assert "a-callback-secret-9876" not in text
    assert 'route="/api/sms/inbound/{secret}"' in text


def test_a_made_up_method_or_status_never_starts_a_series(client):
    """The method is whatever word the caller wrote. Each new one was a series
    of its own, kept until the process ended: a loop could fill the memory."""
    client.get("/metrics")
    before = len(metrics.REQUESTS.values)
    for i in range(50):
        client.request(f"ZZTOP{i}", "/api/health-check-nobody-has")
        metrics.request_done("GET", "unmatched", 700 + i, 0.01)
    text = client.get("/metrics").text
    assert "ZZTOP" not in text and 'status="7' not in text
    assert 'method="other"' in text and _value(text, "annrakshak_http_requests_total", method="GET",
                                               route="unmatched", status="other") >= 50
    assert len(metrics.REQUESTS.values) <= before + 3
    # The ones we do know keep their names, a WebSocket and one that never answered included.
    metrics.request_done("WS", "/api/live/{token}", 101, 1)
    metrics.request_done("GET", "/x", None, 1)
    assert 'method="WS",route="/api/live/{token}",status="101"' in metrics.render()
    assert 'route="/x",status="none"' in metrics.render()


def test_a_family_stops_growing_when_it_is_full(monkeypatch):
    monkeypatch.setattr(metrics, "MAX_SERIES", 5)
    fams = [metrics.Counter("annrakshak_test_total", "test only"), metrics.Gauge("annrakshak_test_now", "test only"),
            metrics.Histogram("annrakshak_test_full_seconds", "test only")]
    try:
        for i in range(40):
            fams[0].inc(route=f"/{i}", status=200)
            fams[1].set(i, route=f"/{i}")
            fams[2].observe(0.1, route=f"/{i}")
        fams[0].inc(route="/0", status=200)             # one already kept goes on being counted
        assert [len(f.values) for f in fams[:2]] == [6, 6] and len(fams[2].buckets) == len(fams[2].sums) == 6
        text = metrics.render()
        assert _value(text, "annrakshak_test_total", route="other", status="other") == 35
        assert _value(text, "annrakshak_test_total", route="/0", status=200) == 2
        assert _value(text, "annrakshak_test_full_seconds_count", route="other") == 35
    finally:
        for f in fams:
            metrics._REGISTRY.remove(f)


def test_the_histogram_is_cumulative_and_its_count_is_its_last_bucket():
    h = metrics.Histogram("annrakshak_test_seconds", "test only")
    try:
        for s in (0.01, 0.3, 4.0, 60.0):
            h.observe(s, route="/x")
        lines = dict(line.rsplit(" ", 1) for line in h.lines())
        assert lines['annrakshak_test_seconds_bucket{route="/x",le="0.05"}'] == "1"
        assert lines['annrakshak_test_seconds_bucket{route="/x",le="0.5"}'] == "2"
        assert lines['annrakshak_test_seconds_bucket{route="/x",le="5"}'] == "3"
        assert lines['annrakshak_test_seconds_bucket{route="/x",le="+Inf"}'] == "4"
        assert lines['annrakshak_test_seconds_count{route="/x"}'] == "4"
        assert float(lines['annrakshak_test_seconds_sum{route="/x"}']) == pytest.approx(64.31)
    finally:
        metrics._REGISTRY.remove(h)


def test_a_label_value_cannot_break_the_format():
    assert metrics._fmt((("route", 'a"b\\c\nd'),)) == '{route="a\\"b\\\\c\\nd"}'


def test_the_watcher_s_last_success_and_its_failures_are_there(monkeypatch):
    monkeypatch.setattr(watch, "cycle", lambda: {"farms": 3, "errors": 1, "at": "now"})
    watch.sweep()
    text = metrics.render()
    assert _value(text, "annrakshak_watch_last_success_timestamp_seconds") > 1.7e9
    assert _value(text, "annrakshak_watch_farm_errors_total") >= 1

    failed_before = _value(text, "annrakshak_watch_failures_total") or 0

    def broken():
        raise RuntimeError("database gone")

    monkeypatch.setattr(watch, "cycle", broken)
    with pytest.raises(RuntimeError):
        watch.sweep()
    assert _value(metrics.render(), "annrakshak_watch_failures_total") == failed_before + 1


def test_every_message_to_a_farmer_is_counted_by_how_it_went():
    from app import mailer, sms

    before = _value(metrics.render(), "annrakshak_outbound_total", channel="email", outcome="outbox") or 0
    status, _ = mailer.send("farmer@example.org", "subject", "text", "<p>html</p>")
    assert status == "outbox"
    assert _value(metrics.render(), "annrakshak_outbound_total", channel="email", outcome="outbox") == before + 1

    failed = _value(metrics.render(), "annrakshak_outbound_total", channel="sms", outcome="failed") or 0
    assert sms.send("9876543210", "hello", kind="warning")[0] == "failed"  # sms is off in tests
    assert _value(metrics.render(), "annrakshak_outbound_total", channel="sms", outcome="failed") == failed + 1


def test_production_shows_them_only_to_the_scraper_with_the_token(client, monkeypatch):
    monkeypatch.setattr(main, "PROD", True)
    monkeypatch.setattr(main.config, "METRICS_TOKEN", "")
    assert client.get("/metrics").status_code == 404, "no token set: nobody reads them"

    monkeypatch.setattr(main.config, "METRICS_TOKEN", "scrape-me-0123456789")
    assert client.get("/metrics").status_code == 404
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    r = client.get("/metrics", headers={"Authorization": "Bearer scrape-me-0123456789"})
    assert r.status_code == 200 and "annrakshak_http_requests_total" in r.text
    assert r.headers["content-type"].startswith("text/plain; version=0.0.4")


def test_the_model_in_use_is_reported(client):
    text = client.get("/metrics").text
    assert _value(text, "annrakshak_model_is_stub") == 1  # tests force the labelled stub
