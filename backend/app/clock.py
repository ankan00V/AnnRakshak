# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""The app's one clock: India's wall clock, whatever the host's own is set to.

Every time this app stores or compares is Indian Standard Time, held naive
(no tzinfo) because that is how the columns are declared and how a browser in
India reads an ISO string back. There used to be three clocks:

  * datetime.now() and date.today(): the host's, which is UTC in the container
    (python:3.12-slim sets no TZ) and IST on a laptop in Pune;
  * agroweather.now_ist(): India's, naive, used by the alert watcher;
  * server_default=func.now(): the database's, UTC on Neon and in SQLite.

Mixed, they made a case's eight-hour response window expire after two and a
half hours in Docker (assigned on the host's UTC clock, swept on India's),
inflated every "waiting for" by five and a half hours on a laptop (UTC
created_at against a local now), reset the daily SMS and email caps at 05:30
and let an alert issued just after midnight be issued again under yesterday's
date. So: one clock, here, and nothing else in the app calls datetime.now(),
date.today() or func.now() for a value it keeps or compares.

Tests replace `now` (monkeypatch.setattr(clock, "now", ...)); `today` follows
it, so a test that moves the clock moves the date with it.

Data written before this module existed keeps whichever clock wrote it, and
nothing shifts it: a row does not say which clock that was (a container's UTC
or a laptop's IST). On a server that ran in UTC those rows read five and a
half hours old once, at the upgrade; the README's deploy notes say what that
does to open cases and sign-ins on the day.
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def now() -> datetime:
    """This moment in India, naive, to the second."""
    return datetime.now(IST).replace(tzinfo=None, microsecond=0)


def today() -> date:
    """India's date. Between midnight and 05:30 this is already tomorrow by
    UTC's reckoning, which is the point."""
    return now().date()


def from_timestamp(ts: float) -> datetime:
    """A Unix time (as weather services send it) on India's wall clock, naive."""
    return datetime.fromtimestamp(ts, IST).replace(tzinfo=None)
