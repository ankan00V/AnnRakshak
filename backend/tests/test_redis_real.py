# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The same hand-overs, through a real Redis server.

tests/test_live_redis.py proves the cross-container logic against a stand-in
that gives each command Redis's meaning. A stand-in is written from what we
believe Redis does; this file checks that belief against redis-server itself:
the shape of a pub/sub message, an expiry, SET NX, GETDEL, a pipeline, all
with the redis==5 client the image installs.

It runs only when ANNRAKSHAK_TEST_REDIS_URL names a throwaway server (CI starts
one beside the backend job). The database it names is emptied before and after
every test, so a URL that is not plainly local is refused, as the suite does
for a test database.
"""

from __future__ import annotations

import asyncio
import os
import time
from urllib.parse import urlsplit

import pytest

from app import cache
from app.routers import live as R
import test_live
import test_live_redis as stand_in

URL = os.environ.get("ANNRAKSHAK_TEST_REDIS_URL", "").strip()
pytestmark = pytest.mark.skipif(not URL, reason="set ANNRAKSHAK_TEST_REDIS_URL to run against a real Redis")

if URL and (urlsplit(URL).hostname or "").lower() not in ("localhost", "127.0.0.1", "::1", "redis", "cache"):
    raise SystemExit(f"ANNRAKSHAK_TEST_REDIS_URL points at {urlsplit(URL).hostname}; these tests empty the "
                     "database they are given, so only a local Redis is accepted.")

client = test_live.client


class Recorded:
    """The real client, with what was published kept for the assertions that
    the stand-in answers from memory. Every other command goes straight through."""

    def __init__(self, r):
        self._r = r
        self.published: list[tuple[str, str]] = []

    def publish(self, channel, message):
        self.published.append((channel, message))
        return self._r.publish(channel, message)

    def calls(self) -> list[str]:
        return list(self._r.scan_iter(R.K_CALL + "*"))

    def __getattr__(self, name):
        return getattr(self._r, name)


@pytest.fixture()
def real():
    """A connection to the server under test, emptied either side."""
    import redis  # noqa: PLC0415

    r = redis.from_url(URL, decode_responses=True, socket_timeout=3, socket_connect_timeout=3)
    r.flushdb()
    yield r
    r.flushdb()
    r.close()


@pytest.fixture()
def through_redis(client, real, monkeypatch):
    """The app pointed at the real server, every container's tables empty."""
    rec = Recorded(real)
    monkeypatch.setattr(cache, "REDIS_URL", URL)
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    monkeypatch.setattr(cache, "client", lambda: rec)
    monkeypatch.setattr(R, "_listener", None)
    monkeypatch.setattr(R, "ACK_SECONDS", 0.4)
    stand_in.another_container()
    yield rec
    stand_in.another_container()


# --- the primitives the rest stands on -----------------------------------------

def test_the_shared_cache_counts_and_expires_on_the_server(real, monkeypatch):
    monkeypatch.setattr(cache, "REDIS_URL", URL)
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    cache.set_json("probe", {"tal": "बुरशी"}, ttl_s=1)
    assert cache.get_json("probe") == {"tal": "बुरशी"}
    assert real.get(cache.NS + "probe") is not None, "the value never reached the server"
    assert [cache.hit("ip:probe", 60) for _ in range(3)] == [1, 2, 3]
    time.sleep(1.2)
    assert cache.get_json("probe") is None, "an expired value was served"


def test_only_one_instance_holds_the_watcher_lease(real, monkeypatch):
    monkeypatch.setattr(cache, "REDIS_URL", URL)
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    monkeypatch.setattr(cache, "INSTANCE", "container-a")
    assert cache.leader("watch", 30)
    monkeypatch.setattr(cache, "INSTANCE", "container-b")
    assert not cache.leader("watch", 30), "two containers both believed they ran the watcher"
    monkeypatch.setattr(cache, "INSTANCE", "container-a")
    assert cache.leader("watch", 30), "the holder lost its own lease on renewal"


def test_one_sweep_at_a_time_and_only_its_holder_lets_go(real, monkeypatch):
    """The release is a compare-and-delete script: it runs on the server."""
    monkeypatch.setattr(cache, "REDIS_URL", URL)
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    held = cache.acquire("watch-sweep", 30)
    assert held and cache.acquire("watch-sweep", 30) is None
    cache.release("watch-sweep", "another-container:token")
    assert cache.acquire("watch-sweep", 30) is None, "a lock was released by someone who did not hold it"
    cache.release("watch-sweep", held)
    assert real.get(cache.NS + "lock:watch-sweep") is None
    assert cache.acquire("watch-sweep", 30)


def test_an_event_published_on_one_instance_reaches_another(real, monkeypatch):
    """The message shape the listener parses is the server's, not ours."""
    monkeypatch.setattr(cache, "REDIS_URL", URL)
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    got: list[tuple[int, dict]] = []

    async def scenario():
        task = asyncio.create_task(cache.listen(lambda farm, event: got.append((farm, event))))
        try:
            end = time.monotonic() + 5
            while not got and time.monotonic() < end:
                await asyncio.to_thread(cache.publish, 7, {"type": "alert", "title": "करपा"})
                await asyncio.sleep(0.2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert got and got[0] == (7, {"type": "alert", "title": "करपा"})


# --- the hand-overs, end to end ------------------------------------------------

@pytest.mark.parametrize("journey", [
    stand_in.test_a_walk_dropped_on_one_container_is_picked_up_on_another,
    stand_in.test_a_video_dropped_on_one_container_is_finished_on_another,
    stand_in.test_an_answer_lost_on_the_way_is_given_again_by_another_container,
    stand_in.test_the_old_token_still_works_on_another_container_when_ready_never_arrived,
    stand_in.test_a_token_nobody_holds_is_refused_quickly_even_with_redis,
], ids=lambda f: f.__name__.removeprefix("test_"))
def test_a_dropped_call_crosses_containers_through_a_real_redis(client, through_redis, journey):
    journey(client, through_redis)


def test_a_line_open_elsewhere_is_let_go_over_a_real_channel(client, through_redis, monkeypatch):
    """The release travels over the server's pub/sub to the listener this
    process starts, in the message shape redis-py really delivers."""
    stand_in.test_a_line_still_open_on_another_container_is_let_go_over_redis(client, through_redis, monkeypatch)
