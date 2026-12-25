# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""A farmer's location leaves the server only as a village, and only on the
terms of the service it goes to.

The point a phone reports is the farmer's doorstep. It used to go out at full
precision to two geocoders before the farmer had agreed to anything. Now it
leaves rounded to three decimals (about 110 m), the precision the answer was
already cached at; BigDataCloud's free client-side geocoder is called from the
farmer's own browser, which is what it is for; and OpenStreetMap's Nominatim
gets at most one request a second from the whole application, a User-Agent
that says how to reach us, and credit on the screen (`source: "osm"`).
"""

import httpx
import pytest

from app import cache, geo


class _Resp:
    status_code = 200

    def __init__(self, body):
        self._body = body

    def json(self):
        return self._body


def _osm(sent: list, body=None):
    """An httpx.Client stand-in that records what was asked of Nominatim."""
    body = body or {"address": {"country_code": "in", "state": "Maharashtra",
                                "state_district": "Bhandara", "village": "Sakoli"}}

    class _Client:
        def __init__(self, *a, headers=None, **k):
            self.headers = headers or {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, params=None, **k):
            sent.append({"url": url, "params": params, "headers": self.headers})
            return _Resp(body)

    return _Client


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    """No cached answers and a fresh turn for Nominatim, so each test sees the fetch."""
    store: dict = {}
    monkeypatch.setattr(cache, "get_json", lambda k: store.get(k))
    monkeypatch.setattr(cache, "set_json", lambda k, v, ttl_s: store.__setitem__(k, v))
    monkeypatch.setattr(cache, "_slots", {})
    return store


def test_the_point_leaves_the_server_rounded_to_a_village(monkeypatch):
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    out = geo.reverse(21.1734567, 79.6512345)
    assert out["district"] == "Bhandara"
    assert (sent[0]["params"]["lat"], sent[0]["params"]["lon"]) == (21.173, 79.651)


def test_nominatim_is_told_who_is_asking_and_how_to_reach_them(monkeypatch):
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    geo.reverse(21.17, 79.65)
    ua = sent[0]["headers"]["User-Agent"]
    assert geo.GEOCODER_CONTACT and geo.GEOCODER_CONTACT in ua
    assert "github.com/annrakshak" not in ua           # the old address went nowhere
    assert ("email" in sent[0]["params"]) is ("@" in geo.GEOCODER_CONTACT)
    assert sent[0]["url"] == geo.NOMINATIM_URL


@pytest.mark.parametrize("contact, email", [("ops@example.org", "ops@example.org"),
                                            ("https://github.com/ankan00V/AnnRakshak", None)])
def test_nominatim_is_given_an_address_only_when_there_is_one(monkeypatch, contact, email):
    """Its `email` parameter is for an address; a project page goes in the
    User-Agent alone, not into a field where it reads as a broken address."""
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    monkeypatch.setattr(geo, "GEOCODER_CONTACT", contact)
    geo.reverse(21.17, 79.65)
    assert sent[0]["params"].get("email") == email


def test_an_answer_from_openstreetmap_says_so_for_the_credit(monkeypatch):
    monkeypatch.setattr(httpx, "Client", _osm([]))
    assert geo.reverse(21.17, 79.65)["source"] == "osm"


def test_the_server_never_calls_the_browser_only_geocoder(monkeypatch):
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    geo.reverse(21.17, 79.65)
    assert all("bigdatacloud" not in s["url"] for s in sent)


def test_what_the_browser_found_is_matched_and_nothing_is_sent_anywhere(monkeypatch):
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    out = geo.reverse(21.17, 79.65, {"state": "maharashtra", "district": "Bhandara District", "village": "Sakoli"})
    assert out == {"state": "Maharashtra", "district": "Bhandara", "village": "Sakoli", "source": "bigdatacloud"}
    assert sent == []


def test_what_a_browser_says_is_never_cached_for_everyone_else(monkeypatch, _fresh):
    """A visitor could claim any village for any point; the shared cache holds
    only answers this server asked for itself."""
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    geo.reverse(21.17, 79.65, {"state": "Kerala", "district": "Idukki", "village": "Nowhere"})
    assert _fresh == {}
    assert geo.reverse(21.17, 79.65)["district"] == "Bhandara"


def test_one_request_a_second_for_the_whole_application(monkeypatch):
    """A second lookup inside the same second, for another point, goes without:
    the farmer types the village instead of the server breaking Nominatim's
    policy."""
    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    assert geo.reverse(21.17, 79.65) is not None
    assert geo.reverse(19.99, 73.79) is None
    assert len(sent) == 1


def test_the_turn_is_shared_by_every_caller_in_the_process():
    assert cache.claim("t", 5.0) is True
    assert cache.claim("t", 5.0) is False
    assert cache.claim("other", 5.0) is True


def test_the_route_passes_on_what_the_browser_found(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    sent: list = []
    monkeypatch.setattr(httpx, "Client", _osm(sent))
    with TestClient(app) as c:
        r = c.get("/api/geo/reverse", params={"lat": 21.17, "lon": 79.65, "state": "Maharashtra",
                                              "district": "Bhandara", "village": "Sakoli"})
    assert r.status_code == 200
    assert r.json()["source"] == "bigdatacloud"
    assert sent == []
