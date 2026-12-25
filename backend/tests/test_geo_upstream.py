# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The place lookups are open to anyone, so they must not be a free geocoder.

/api/geo/reverse took a point anywhere on the globe, asked two outside
services about it for up to eight seconds each on one of the server's worker
threads, and asked again next time if nobody knew it. A stream of made-up
coordinates was therefore a stream of upstream calls -- the project's standing
with free services spent on somebody else -- and enough of them at once held
every worker thread that sign-in and diagnosis also run on.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import cache, config, geo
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


def test_a_burst_of_lookups_does_not_hold_the_server_up(asked, monkeypatch):
    """Each one slept in a worker for up to two seconds waiting for the one
    turn a second, and half a second for room: forty at once and nobody else's
    request was answered until they gave up. More of them than there are
    workers, with every place in the queue taken, and /health still answers."""
    monkeypatch.setattr(geo, "NOMINATIM_EVERY_S", 60.0)
    assert cache.claim("nominatim", 60.0)               # the turn is somebody else's
    done = threading.Barrier(101, timeout=30)

    def lookup(i):
        c.get("/api/geo/reverse", params={"lat": round(10 + i * 0.01, 3), "lon": 77.0})
        done.wait()

    with TestClient(app) as c, ThreadPoolExecutor(100) as pool:
        started = time.monotonic()
        for i in range(100):
            pool.submit(lookup, i)
        assert c.get("/health").status_code == 200
        done.wait()
        # One after another in forty workers, two seconds each was over four.
        assert time.monotonic() - started < 1.9
    assert asked == []


def test_a_farmer_moving_their_field_waits_for_the_turn_and_only_two_at_a_time(asked, monkeypatch):
    """The spot is saved whether or not the place is named, so a turn missed by
    a moment left the field in its old district."""
    monkeypatch.setattr(geo, "NOMINATIM_EVERY_S", 0.3)
    assert cache.claim("nominatim", 0.3)
    geo.reverse(21.17, 79.65, patient=True)
    assert asked == [(21.17, 79.65)]
    monkeypatch.setattr(geo, "NOMINATIM_EVERY_S", 60.0)
    cache.claim("nominatim", 60.0)
    assert geo._patient.acquire(blocking=False) and geo._patient.acquire(blocking=False)
    try:
        started = time.monotonic()
        assert geo.reverse(22.17, 79.65, patient=True) is None
        assert time.monotonic() - started < 1
    finally:
        geo._patient.release()
        geo._patient.release()


def test_a_lookup_refused_its_turn_spends_none_of_the_minutes_lookups(asked, monkeypatch):
    monkeypatch.setattr(geo, "NOMINATIM_EVERY_S", 60.0)
    assert cache.claim("nominatim", 60.0)
    for i in range(5):
        assert geo.reverse(21.0 + i / 10, 79.65) is None
    assert cache.peek("geo:upstream", 60) == 0          # left for village search and sign-up


def test_one_address_cannot_take_every_turn(asked, monkeypatch):
    monkeypatch.setattr(config, "TRUST_PROXY", 1)
    with TestClient(app) as c:
        def ask(ip, i):
            c.get("/api/geo/reverse", params={"lat": round(20 + i / 100, 2), "lon": 79.65},
                  headers={"x-forwarded-for": ip})
        for i in range(geo.NOMINATIM_PER_ASKER + 5):
            ask("203.0.113.9", i)
        assert len(asked) == geo.NOMINATIM_PER_ASKER
        ask("198.51.100.7", 90)
        assert len(asked) == geo.NOMINATIM_PER_ASKER + 1    # the next farmer still gets theirs


def test_one_address_cannot_spend_everybodys_village_searches(monkeypatch):
    monkeypatch.setattr(geo.httpx, "Client", lambda **k: (_ for _ in ()).throw(geo.httpx.ConnectError("offline")))
    for i in range(geo.SEARCHES_PER_ASKER + 10):
        assert geo.search(f"village {i}", asker="203.0.113.9") == []
    assert cache.peek("geo:upstream", 60) == geo.SEARCHES_PER_ASKER < geo.UPSTREAM_PER_MINUTE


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


def test_one_farmer_has_one_allowance_and_one_wait_however_many_fields(asked, monkeypatch):
    """The lookups for moving a field were counted by the field, so an account
    with twenty had twenty allowances, and could sleep in both of the places
    the server keeps for a farmer waiting their turn."""
    from app.models import Farm
    from app.routers import farmer

    homes: list[str] = []
    monkeypatch.setattr(geo, "locate", lambda state, district, village=None, *, asker:
                        homes.append(asker) or {"lat": 10.0, "lon": 77.0})
    fields = [Farm(id=i, user_id=7, district="Bhandara", state="Maharashtra", is_demo=False) for i in (1, 2)]
    for i in range(geo.NOMINATIM_PER_ASKER + 4):
        farmer._set_spot(None, fields[i % 2], round(20 + i / 100, 2), 79.65, confirmed=True)
    assert len(asked) == geo.NOMINATIM_PER_ASKER and set(homes) == {"user:7"}

    monkeypatch.setattr(cache, "_counts", {})
    monkeypatch.setattr(geo, "NOMINATIM_EVERY_S", 60.0)
    assert cache.claim("nominatim", 60.0)               # nobody's turn comes: whoever waits, waits it out
    started, took = time.monotonic(), []
    with ThreadPoolExecutor(2) as pool:
        for f in [pool.submit(farmer._set_spot, None, field, 25.0 + field.id, 79.65, True) for field in fields]:
            f.add_done_callback(lambda _: took.append(time.monotonic() - started))
    assert took[0] < 1 <= geo.NOMINATIM_WAIT_S <= took[1] + 0.1     # one waited; the other was answered


def test_every_caller_of_locate_says_who_it_is_for(monkeypatch):
    seen = []
    monkeypatch.setattr(geo, "search", lambda q, limit=8, *, asker=None: seen.append(asker) or [])
    with pytest.raises(TypeError):
        geo.locate("Maharashtra", "Bhandara")
    geo.locate("Maharashtra", "Bhandara", "Sakoli", asker="user:7")
    assert seen == ["user:7"] * 3
