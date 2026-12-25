# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""One sweep at a time across every container, and a believable caller address
behind the proxy.

The weather sweep sends alerts, pushes and SMS. Two of them at once send each
of those twice, and a farmer woken twice at dawn by the same warning stops
reading them. Leadership used to "fail open": any Redis error made every
container its own leader. And the supervisor's "run now" took no lease at all.
"""

from __future__ import annotations

import pytest

from app import cache, limits, watch
from test_auth import _expert, client, mail  # noqa: F401  fixtures


class Broken:
    """A Redis client whose server has gone away mid-conversation."""

    def __getattr__(self, name):
        def fail(*a, **k):
            raise ConnectionError("redis went away")
        return fail


@pytest.fixture()
def alone(monkeypatch):
    """No Redis configured: this process is the whole deployment."""
    monkeypatch.setattr(cache, "REDIS_URL", None)
    monkeypatch.setattr(cache, "_client", None)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    monkeypatch.setattr(cache, "_locks", {})
    return monkeypatch


@pytest.fixture()
def redis_down(monkeypatch):
    """Redis configured, and not answering."""
    monkeypatch.setattr(cache, "REDIS_URL", "redis://cache:6379/0")
    monkeypatch.setattr(cache, "_locks", {})
    monkeypatch.setattr(cache, "client", lambda: None)
    return monkeypatch


def test_alone_this_process_leads(alone):
    assert cache.leader("watch", 60)


def test_with_redis_down_nobody_leads(redis_down):
    """Every container would otherwise sweep, and send, at once."""
    assert not cache.leader("watch", 60)
    assert cache.acquire("watch-sweep", 60) is None


def test_a_redis_error_mid_lease_is_not_leadership(monkeypatch):
    monkeypatch.setattr(cache, "REDIS_URL", "redis://cache:6379/0")
    monkeypatch.setattr(cache, "_down_until", 0.0)
    monkeypatch.setattr(cache, "_client", Broken())
    assert not cache.leader("watch", 60)
    monkeypatch.setattr(cache, "_down_until", 0.0)
    monkeypatch.setattr(cache, "_client", Broken())
    assert cache.acquire("watch-sweep", 60) is None


def test_a_lock_is_held_once_and_released_only_by_its_holder(alone):
    first = cache.acquire("watch-sweep", 60)
    assert first
    assert cache.acquire("watch-sweep", 60) is None
    cache.release("watch-sweep", "somebody-else")
    assert cache.acquire("watch-sweep", 60) is None, "a stranger released our lock"
    cache.release("watch-sweep", first)
    again = cache.acquire("watch-sweep", 60)
    assert again and again != first
    cache.release("watch-sweep", again)
    cache.release("watch-sweep", None)  # harmless


def test_a_lock_lapses_if_its_holder_dies(alone):
    assert cache.acquire("watch-sweep", -1)  # already past its time
    assert cache.acquire("watch-sweep", 60)


def test_a_sweep_waits_for_the_one_already_running(alone):
    ran = []
    alone.setattr(watch, "cycle", lambda: ran.append(1) or {"farms": 0})
    token = cache.acquire(watch.SWEEP_LOCK, 60)
    with pytest.raises(watch.SweepBusy):
        watch.sweep()
    assert ran == []
    cache.release(watch.SWEEP_LOCK, token)
    assert watch.sweep() == {"farms": 0}
    assert cache.acquire(watch.SWEEP_LOCK, 60), "a finished sweep kept its lock"


def test_a_failed_sweep_lets_go_of_the_lock(alone):
    def boom():
        raise RuntimeError("weather service down")
    alone.setattr(watch, "cycle", boom)
    with pytest.raises(RuntimeError):
        watch.sweep()
    assert cache.acquire(watch.SWEEP_LOCK, 60)


def test_run_now_is_refused_while_a_sweep_runs(client, mail, monkeypatch):  # noqa: F811
    monkeypatch.setattr(cache, "_locks", {})
    monkeypatch.setattr(watch, "cycle", lambda: {"farms": 0})
    _expert(client, mail, verified=True, supervisor=True)
    token = cache.acquire(watch.SWEEP_LOCK, 60)
    r = client.post("/api/officials/watch/run")
    assert r.status_code == 409 and "already running" in r.json()["detail"]
    cache.release(watch.SWEEP_LOCK, token)
    assert client.post("/api/officials/watch/run").json() == {"farms": 0}


def test_with_redis_down_a_sweep_says_it_cannot_start_not_that_one_is_running(redis_down):
    """acquire() answers None both when somebody holds the lock and when Redis,
    which holds it, is not answering. Only the first means alerts are coming."""
    ran = []
    redis_down.setattr(watch, "cycle", lambda: ran.append(1) or {"farms": 0})
    with pytest.raises(watch.SweepUnreachable):
        watch.sweep()
    assert ran == []


def test_run_now_with_redis_down_says_no_sweep_will_run(client, mail, monkeypatch):  # noqa: F811
    """It used to answer 409 "already running; its alerts are on their way",
    and a supervisor waited for alerts nothing was going to send."""
    monkeypatch.setattr(watch, "cycle", lambda: {"farms": 0})
    _expert(client, mail, verified=True, supervisor=True)
    monkeypatch.setattr(cache, "REDIS_URL", "redis://cache:6379/0")
    monkeypatch.setattr(cache, "client", lambda: None)
    r = client.post("/api/officials/watch/run")
    assert r.status_code == 503
    assert "unreachable" in r.json()["detail"] and "on their way" not in r.json()["detail"]
    assert r.headers["Retry-After"] == str(cache.RETRY_AFTER_S)


# --- who is asking, behind a proxy -------------------------------------------

@pytest.mark.parametrize("header,hops,caller", [
    (None, 1, None),                                   # no header: the socket's address
    ("203.0.113.9", 0, None),                          # no proxy: the header is the caller's own
    ("203.0.113.9", 1, "203.0.113.9"),                 # Caddy, which replaces an untrusted header
    ("6.6.6.6, 203.0.113.9", 1, "203.0.113.9"),        # a proxy that appends: the forged entry is ignored
    ("6.6.6.6, 203.0.113.9, 10.0.0.2", 2, "203.0.113.9"),  # a load balancer, then Caddy
    ("203.0.113.9", 2, "203.0.113.9"),                 # fewer entries than proxies: still a proxy's
    (" , ", 1, None),
])
def test_only_the_proxies_own_entries_are_believed(header, hops, caller):
    assert limits.forwarded_for(header, hops) == caller
