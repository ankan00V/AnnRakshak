"""Redis (Upstash) for what one process can't do alone, with an in-process
fallback so a Redis outage — or no REDIS_URL at all (tests, a laptop) —
degrades to single-instance behaviour instead of an error.

  get_json / set_json   shared cache (weather bundles, soil, translations)
  hit                   fixed-window rate limits (paid Sarvam calls, emails, pushes)
  claim                 one turn per interval for us, across instances (Nominatim's 1/s)
  leader                "only one watcher runs" across API instances
  hold / let_go         one holder of a piece of work at a time, across instances
  publish / listen      in-app events to every instance's open app tabs (SSE)

Keys are namespaced 'ar:'. Values are JSON. Nothing secret is stored.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable

from app.config import REDIS_URL

log = logging.getLogger("annrakshak.cache")
NS = "ar:"
EVENTS = NS + "events"
RETRY_AFTER_S = 60

_client = None
_down_until = 0.0
_lock = threading.Lock()
_mem: dict[str, tuple[float, object]] = {}
_counts: dict[str, tuple[float, int]] = {}
INSTANCE = f"{os.getpid()}-{time.time_ns()}"


def client():
    """The shared Redis client, or None while Redis is not configured or down."""
    global _client, _down_until
    if not REDIS_URL or time.time() < _down_until:
        return None
    if _client is None:
        with _lock:
            if _client is None:
                try:
                    import redis  # noqa: PLC0415

                    c = redis.from_url(REDIS_URL, socket_timeout=3, socket_connect_timeout=3,
                                       health_check_interval=30, decode_responses=True)
                    c.ping()
                    _client = c
                except Exception as e:  # noqa: BLE001
                    _down(e)
                    return None
    return _client


def _down(e: Exception) -> None:
    global _client, _down_until
    log.warning("redis unavailable (%s); using in-process fallback for %ss", type(e).__name__, RETRY_AFTER_S)
    _client, _down_until = None, time.time() + RETRY_AFTER_S


def available() -> bool:
    return client() is not None


# --------------------------------------------------------------------------
# Cache
# --------------------------------------------------------------------------

def get_json(key: str):
    r = client()
    if r is not None:
        try:
            raw = r.get(NS + key)
            return json.loads(raw) if raw else None
        except Exception as e:  # noqa: BLE001
            _down(e)
    hit = _mem.get(key)
    return hit[1] if hit and hit[0] > time.time() else None


def set_json(key: str, value, ttl_s: int) -> None:
    r = client()
    if r is not None:
        try:
            r.set(NS + key, json.dumps(value, ensure_ascii=False), ex=ttl_s)
            return
        except Exception as e:  # noqa: BLE001
            _down(e)
    _mem[key] = (time.time() + ttl_s, value)


# --------------------------------------------------------------------------
# Rate limits and leadership
# --------------------------------------------------------------------------

def hit(key: str, window_s: int) -> int:
    """Count one event in the current fixed window; returns the count so far."""
    bucket = f"{NS}rl:{key}:{int(time.time() // window_s)}"
    r = client()
    if r is not None:
        try:
            pipe = r.pipeline()
            pipe.incr(bucket)
            pipe.expire(bucket, window_s + 5)
            return int(pipe.execute()[0])
        except Exception as e:  # noqa: BLE001
            _down(e)
    exp, n = _counts.get(bucket, (time.time() + window_s, 0))
    _counts[bucket] = (exp, n + 1)
    for k in [k for k, (e, _) in _counts.items() if e < time.time()]:
        _counts.pop(k, None)
    return n + 1


_slots: dict[str, float] = {}
_slot_lock = threading.Lock()


def claim(name: str, interval_s: float) -> bool:
    """Take the one turn `name` gets every `interval_s`, across every instance.

    A rate limit for *us*, not for a visitor: some services allow an
    application one request a second however many servers it runs on, and a
    per-visitor limit cannot keep that promise. False means someone else had
    this turn; ask again shortly or go without."""
    r = client()
    if r is not None:
        try:
            return bool(r.set(f"{NS}slot:{name}", INSTANCE, nx=True, px=max(1, int(interval_s * 1000))))
        except Exception as e:  # noqa: BLE001
            _down(e)
    with _slot_lock:
        now = time.monotonic()
        if _slots.get(name, 0.0) > now:
            return False
        _slots[name] = now + interval_s
        return True


def leader(name: str, ttl_s: int) -> bool:
    """True if this instance holds (or just took) the named lease. Without Redis
    every process is its own leader — the single-instance case."""
    r = client()
    if r is None:
        return True
    key = f"{NS}lease:{name}"
    try:
        if r.set(key, INSTANCE, nx=True, ex=ttl_s):
            return True
        if r.get(key) == INSTANCE:
            r.expire(key, ttl_s)
            return True
        return False
    except Exception as e:  # noqa: BLE001
        _down(e)
        return True


_holds: dict[str, tuple[float, str]] = {}

_LET_GO = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
"""Delete the key only if it is still ours: a hold that outlived its ttl may
already belong to someone else, and must not be taken from them."""


def hold(name: str, ttl_s: float) -> str | None:
    """Take `name` for one piece of work, across instances; None if someone has it.

    Unlike `leader`, two requests on the same instance are two holders, so it
    keeps a second press of a button off work the first is still doing. The
    ttl is how long a holder that died without letting go keeps it. Give the
    returned token back to `let_go` when the work is done."""
    token = uuid.uuid4().hex
    r = client()
    if r is not None:
        try:
            ok = r.set(f"{NS}hold:{name}", token, nx=True, px=max(1, int(ttl_s * 1000)))
            return token if ok else None
        except Exception as e:  # noqa: BLE001
            _down(e)
    with _slot_lock:
        now = time.monotonic()
        held = _holds.get(name)
        if held is not None and held[0] > now:
            return None
        _holds[name] = (now + ttl_s, token)
        return token


def let_go(name: str, token: str) -> None:
    """Give back a hold taken with `hold`, if it is still this holder's."""
    r = client()
    if r is not None:
        try:
            r.eval(_LET_GO, 1, f"{NS}hold:{name}", token)
            return
        except Exception as e:  # noqa: BLE001
            _down(e)
    with _slot_lock:
        if _holds.get(name, (0.0, ""))[1] == token:
            del _holds[name]


# --------------------------------------------------------------------------
# Events for open app tabs, across instances
# --------------------------------------------------------------------------

def publish(farm_id: int, event: dict) -> bool:
    """Send to every instance (each fans out to its own tabs). False = do it locally."""
    r = client()
    if r is None:
        return False
    try:
        r.publish(EVENTS, json.dumps({"farm_id": farm_id, "event": event}, ensure_ascii=False))
        return True
    except Exception as e:  # noqa: BLE001
        _down(e)
        return False


async def listen(deliver: Callable[[int, dict], object]) -> None:
    """Run forever: relay Redis events to this instance's tabs. Reconnects."""
    if not REDIS_URL:
        return
    import redis.asyncio as aredis  # noqa: PLC0415

    while True:
        try:
            r = aredis.from_url(REDIS_URL, decode_responses=True, socket_connect_timeout=5, health_check_interval=30)
            async with r.pubsub() as ps:
                await ps.subscribe(EVENTS)
                async for msg in ps.listen():
                    if msg.get("type") != "message":
                        continue
                    try:
                        m = json.loads(msg["data"])
                        deliver(int(m["farm_id"]), m["event"])
                    except (ValueError, KeyError, TypeError):
                        continue
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            # A shutdown that lands while the connection is being torn down
            # surfaces as the teardown's own error (a TimeoutError on a dead
            # socket), not as CancelledError. Treating that as a network blip
            # and reconnecting swallowed the shutdown, and the server hung on
            # "Waiting for application shutdown" and could not reload.
            task = asyncio.current_task()
            if task is not None and task.cancelling():
                raise asyncio.CancelledError from e
            log.warning("redis events: %s; reconnecting", type(e).__name__)
            await asyncio.sleep(5)
