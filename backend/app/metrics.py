# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The numbers a district pilot is run from, at GET /metrics.

The JSON log says what happened to one request; these say how the service is
doing: how long a diagnosis takes this week, whether the watcher's last sweep
went through and when, how many SMS, emails and phone notifications went out
and how many failed. They are written in Prometheus's text format, which every
monitoring system reads, and kept in this process: each container reports its
own and the scraper adds them up.

Written here rather than with a client library because the whole of it is a few
counters and one histogram, and a dependency in the server image is one more
thing to keep patched.

Who may read them: anyone on a laptop. In production only a scraper that
presents ANNRAKSHAK_METRICS_TOKEN as a bearer token, and nobody at all while no
token is set; deploy/Caddyfile also refuses /metrics from the internet, so the
scraper asks the API container directly on the compose network.

Labels are kept to what has few values: a route is its template
(/api/farms/{farm_id}), never the address as called, so a farm id or a secret
in a path never becomes a label (or a series of its own). What the caller chooses
freely, the method, is counted under its name only when it is one we know. And
a family that has MAX_SERIES of them counts every new one as "other": each
series is kept for the life of the process, so a label nobody thought about
must cost a wrong number and not the server's memory.
"""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from http import HTTPStatus

_lock = threading.Lock()

# Seconds. A photograph's diagnosis is the slow request (one to a few seconds
# on CPU); a page of the app is milliseconds. Thirty is where a phone gives up.
BUCKETS = (0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0)

MAX_SERIES = 3000
"""The most label combinations one family keeps. Every route answered with
every status the app gives is under a thousand."""

METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "WS"})
"""The methods counted by name; WS is a WebSocket (logs.RequestLog)."""

STATUSES = frozenset(int(s) for s in HTTPStatus)

_Labels = tuple[tuple[str, str], ...]


class _Family:
    def __init__(self, name: str, kind: str, help_: str) -> None:
        self.name, self.kind, self.help = name, kind, help_
        self.values: dict[_Labels, float] = {}
        _REGISTRY.append(self)

    @staticmethod
    def _key(labels: dict[str, object]) -> _Labels:
        return tuple(sorted((k, str(v)) for k, v in labels.items()))

    @staticmethod
    def _admit(key: _Labels, kept: dict) -> _Labels:
        """The series this sample goes to: its own, or the one for the rest
        once the family is full. Called with the lock held."""
        if key in kept or len(kept) < MAX_SERIES:
            return key
        return tuple((k, "other") for k, _ in key)

    def lines(self) -> list[str]:
        return [f"{self.name}{_fmt(k)} {_num(v)}" for k, v in sorted(self.values.items())]


class Counter(_Family):
    def __init__(self, name: str, help_: str) -> None:
        super().__init__(name, "counter", help_)

    def inc(self, amount: float = 1, **labels) -> None:
        key = self._key(labels)
        with _lock:
            key = self._admit(key, self.values)
            self.values[key] = self.values.get(key, 0) + amount


class Gauge(_Family):
    def __init__(self, name: str, help_: str) -> None:
        super().__init__(name, "gauge", help_)

    def set(self, value: float, **labels) -> None:
        with _lock:
            self.values[self._admit(self._key(labels), self.values)] = value


class Histogram(_Family):
    def __init__(self, name: str, help_: str) -> None:
        super().__init__(name, "histogram", help_)
        self.buckets: dict[_Labels, list[int]] = {}
        self.sums: dict[_Labels, float] = {}

    def observe(self, seconds: float, **labels) -> None:
        key = self._key(labels)
        with _lock:
            key = self._admit(key, self.buckets)
            counts = self.buckets.setdefault(key, [0] * (len(BUCKETS) + 1))
            for i, edge in enumerate(BUCKETS):
                if seconds <= edge:
                    counts[i] += 1
            counts[-1] += 1  # +Inf, which is also the count
            self.sums[key] = self.sums.get(key, 0.0) + seconds

    def lines(self) -> list[str]:
        out = []
        for key in sorted(self.buckets):
            counts = self.buckets[key]
            for edge, n in zip((*map(_num, BUCKETS), "+Inf"), counts):
                out.append(f"{self.name}_bucket{_fmt(key + (('le', edge),))} {n}")
            out.append(f"{self.name}_sum{_fmt(key)} {_num(self.sums[key])}")
            out.append(f"{self.name}_count{_fmt(key)} {counts[-1]}")
        return out


_REGISTRY: list[_Family] = []


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else repr(float(v))


def _escape(v: str) -> str:
    return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _fmt(labels: _Labels) -> str:
    return "{" + ",".join(f'{k}="{_escape(v)}"' for k, v in labels) + "}" if labels else ""


def render() -> str:
    """Everything, in Prometheus's text exposition format (version 0.0.4)."""
    out = []
    with _lock:
        for fam in _REGISTRY:
            out.append(f"# HELP {fam.name} {fam.help}")
            out.append(f"# TYPE {fam.name} {fam.kind}")
            out.extend(fam.lines())
    return "\n".join(out) + "\n"


# --- what is measured ------------------------------------------------------

REQUESTS = Counter("annrakshak_http_requests_total",
                   "Requests answered, by method, route template and status.")
LATENCY = Histogram("annrakshak_http_request_duration_seconds",
                    "Time from the request arriving to the response finishing, by route template.")
WATCH_LAST_SUCCESS = Gauge("annrakshak_watch_last_success_timestamp_seconds",
                           "Unix time the watcher's last sweep finished. Alert when it is older than a few intervals.")
WATCH_DURATION = Gauge("annrakshak_watch_last_duration_seconds", "How long the watcher's last sweep took.")
WATCH_FAILURES = Counter("annrakshak_watch_failures_total", "Sweeps that failed outright.")
WATCH_ERRORS = Counter("annrakshak_watch_farm_errors_total",
                       "Farms a sweep could not finish (the sweep itself carried on).")
OUTBOUND = Counter("annrakshak_outbound_total",
                   "Messages to farmers and officers, by channel (sms, email, push) and outcome.")
MODEL_STUB = Gauge("annrakshak_model_is_stub",
                   "1 while the photo model is the labelled stub rather than the trained model.")
STARTED = Gauge("annrakshak_process_start_time_seconds", "Unix time this process started.")
STARTED.set(time.time())


def route_of(scope: dict) -> str:
    """The route template that answered, or 'unmatched' when none did."""
    route = scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def request_done(method: str, route: str, status: int | None, seconds: float) -> None:
    """Count one request. A caller may write any word as its method, and every
    new one used to start a series that was never dropped."""
    REQUESTS.inc(method=method if method in METHODS else "other", route=route,
                 status="none" if status is None else status if status in STATUSES else "other")
    LATENCY.observe(seconds, route=route)


def counts_outbound(channel: str) -> Callable:
    """For a sender returning (status, error): counts each call by its status."""
    def wrap(fn):
        @functools.wraps(fn)
        def inner(*args, **kwargs):
            result = fn(*args, **kwargs)
            OUTBOUND.inc(channel=channel, outcome=result[0])
            return result
        return inner
    return wrap
