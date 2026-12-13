"""The place lookups are open to anyone, so they must not be a free geocoder.

/api/geo/reverse took a point anywhere on the globe, asked two outside
services about it for up to eight seconds each on one of the server's worker
threads, and asked again next time if nobody knew it. A stream of made-up
coordinates was therefore a stream of upstream calls -- the project's standing
with free services spent on somebody else -- and enough of them at once held
every worker thread that sign-in and diagnosis also run on.
"""

import pytest
from fastapi.testclient import TestClient

from app import cache, geo
from app.main import app


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    monkeypatch.setattr(cache, "_mem", {})
    monkeypatch.setattr(cache, "_counts", {})
    # Nominatim's one turn a second is test_geo_terms' subject; here every
    # lookup gets its turn, so what is counted is what this file is about.
    monkeypatch.setattr(cache, "_slots", {})
    monkeypatch.setattr(geo, "NOMINATIM_EVERY_S", 0.0)


@pytest.fixture()
def asked(monkeypatch):
    """Every upstream reverse lookup, recorded; nobody ever knows the place."""
    calls: list[tuple[float, float]] = []

    def nobody(c, lat, lon):
        calls.append((lat, lon))
        return None

    monkeypatch.setattr(geo, "_nominatim", nobody)
    return calls


def test_a_point_outside_india_is_refused_before_anyone_is_asked(asked):
    with TestClient(app) as c:
        r = c.get("/api/geo/reverse", params={"lat": 48.8566, "lon": 2.3522})   # Paris
    assert r.status_code == 422
    assert geo.reverse(48.8566, 2.3522) is None
    assert geo.reverse(-33.86, 151.2) is None                                   # Sydney
    assert asked == []


def test_a_field_in_india_is_still_looked_up(asked, monkeypatch):
    monkeypatch.setattr(geo, "_nominatim",
                        lambda c, lat, lon: {"state": "Maharashtra", "district": "Bhandara", "village": "Sakoli"})
    with TestClient(app) as c:
        r = c.get("/api/geo/reverse", params={"lat": 21.17, "lon": 79.65})
    assert r.status_code == 200 and r.json()["district"] == "Bhandara"
    assert geo.reverse(11.62, 92.72) is not None                                 # Port Blair, in the islands


def test_nobody_knowing_a_point_is_remembered_for_a_while(asked, monkeypatch):
    kept: dict[str, int] = {}
    real_set = cache.set_json
    monkeypatch.setattr(cache, "set_json", lambda k, v, ttl_s: (kept.__setitem__(k, ttl_s), real_set(k, v, ttl_s)))
    assert geo.reverse(21.17, 79.65) is None
    assert geo.reverse(21.17, 79.65) is None
    assert len(asked) == 1                              # the second was answered from the miss
    assert list(kept.values()) == [geo.MISS_CACHE_S]    # briefly, not for the month an answer is kept
    assert geo.MISS_CACHE_S < 86400


def test_a_point_is_rounded_before_it_is_asked(asked):
    geo.reverse(21.170004, 79.650003)
    geo.reverse(21.170401, 79.649999)                   # the same hundred metres
    assert asked == [(21.17, 79.65)]


def test_no_lookup_is_made_while_the_process_has_its_fill_in_flight(asked):
    held = 0
    try:
        while geo._slots.acquire(blocking=False):
            held += 1
        assert held == geo.UPSTREAM_AT_ONCE
        assert geo.reverse(21.17, 79.65) is None
        assert geo.search("sakoli") == []
    finally:
        for _ in range(held):
            geo._slots.release()
    assert asked == []
    geo.reverse(21.17, 79.65)       # and a lookup turned away was not remembered as a miss
    assert len(asked) == 1


def test_no_lookup_is_made_past_the_minutes_allowance(asked, monkeypatch):
    monkeypatch.setattr(cache, "hit", lambda key, window_s: geo.UPSTREAM_PER_MINUTE + 1)
    assert geo.reverse(21.17, 79.65) is None
    assert asked == []


def test_a_slow_geocoder_is_given_up_on_quickly():
    assert geo.TIMEOUT_S <= 3


def test_the_in_process_cache_forgets_the_oldest_when_full(monkeypatch):
    monkeypatch.setattr(cache, "MEM_MAX", 8)
    for i in range(50):
        cache.set_json(f"k{i}", i, ttl_s=600)
    assert len(cache._mem) <= 8
    assert cache.get_json("k49") == 49                  # the newest is kept
    assert cache.get_json("k0") is None                 # the oldest went
