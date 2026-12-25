# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""One clock: India's, whatever the host's is set to.

A container runs on UTC; a laptop in Pune runs on IST. Every test here puts the
host on UTC first, because that is the clock the deployed app actually lives
under and the one that let a case's eight hours run out in two and a half.
"""

from __future__ import annotations

import io
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

from app import clock, services
from app.config import CASE_RESPONSE_HOURS
from app.db import SessionLocal
from app.engine import fieldnow
from app.kb import get_kb
from app.models import Case, Problem
import test_api

client = test_api.client

APP = Path(__file__).resolve().parents[1] / "app"


@pytest.fixture()
def host_on_utc():
    """The process's local time is UTC for the test, as in python:3.12-slim."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = before
        time.tzset()


def test_the_app_clock_is_india_on_a_utc_host(host_on_utc):
    ist = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=5, minutes=30)
    assert abs(clock.now() - ist) < timedelta(seconds=5)
    assert clock.today() == ist.date()
    assert clock.from_timestamp(0) == datetime(1970, 1, 1, 5, 30)


def test_a_new_case_is_stamped_on_the_app_clock_not_the_databases(client, host_on_utc):
    """created_at used to come from the database (func.now(): UTC), and the
    officer's 'waiting for' was read against India's clock: five and a half
    hours old the moment it was opened."""
    test_api._officers(2)
    case_id = test_api.diagnose(client, 1, "unsure")["case"]["id"]
    with SessionLocal() as db:
        case = db.get(Case, case_id)
        problem = db.get(Problem, case.problem_id)
        for name, at in (("case.created_at", case.created_at), ("problem.opened_at", problem.opened_at),
                         ("case.assigned_at", case.assigned_at)):
            assert abs(at - clock.now()) < timedelta(minutes=2), f"{name} is {at}, India says {clock.now()}"


def test_an_officer_keeps_all_eight_hours_on_a_utc_host(client, host_on_utc):
    """The watcher sweeps on India's clock. Assigned on the host's (UTC), the
    eight-hour window closed after two and a half. The window is eight office
    hours (services.office_deadline), so both moments are read on that clock."""
    test_api._officers(3)
    case_id = test_api.diagnose(client, 1, "unsure")["case"]["id"]
    with SessionLocal() as db:
        assigned = db.get(Case, case_id).assigned_at
        three_hours_on = services.office_deadline(assigned, 3)
        assert services.sweep_overdue_cases(db, kb=get_kb(), now=three_hours_on)["moved"] == 0, \
            "the case left its desk three hours into an eight-hour window"
        past_due = services.office_deadline(assigned, CASE_RESPONSE_HOURS) + timedelta(minutes=1)
        assert services.sweep_overdue_cases(db, kb=get_kb(), now=past_due)["moved"] == 1


def test_the_soil_model_is_read_at_this_hour_in_india(host_on_utc):
    """Open-Meteo labels the series in India's time because we ask it to; the
    hour picked has to be India's too, not the container's."""
    today = clock.today()
    times = [f"{today.isoformat()}T{h:02d}:00" for h in range(24)]
    payload = {"hourly": {"time": times, "soil_temperature_0cm": list(range(24))}}
    assert fieldnow._hour_value(payload, "soil_temperature_0cm") == clock.now().hour


def _tiff(value: int) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(np.full((6, 6), value, dtype=np.uint16)).save(buf, format="TIFF")
    return buf.getvalue()


def test_clay_is_read_as_a_percentage_once(tmp_path, monkeypatch):
    """SoilGrids' d_factor turns g/kg into %; dividing by ten again showed a
    heavy black soil's 35 % clay as 3.5 %."""
    monkeypatch.setattr(fieldnow, "SOIL_CACHE", tmp_path)

    def soilgrids(request: httpx.Request) -> httpx.Response:
        layer = lambda name, mean, d: {"name": name, "unit_measure": {"d_factor": d},  # noqa: E731
                                       "depths": [{"values": {"mean": mean}}]}
        return httpx.Response(200, json={"properties": {"layers": [
            layer("phh2o", 78, 10), layer("soc", 120, 10), layer("clay", 350, 10), layer("nitrogen", 90, 100)]}})

    with httpx.Client(transport=httpx.MockTransport(soilgrids)) as c:
        v = fieldnow.soilgrids(20.0, 78.0, client=c)
    assert v["clay_pct"] == 35.0 and v["ph"] == 7.8


def test_the_map_fallback_says_it_is_an_area_figure(tmp_path, monkeypatch):
    """The WCS value is the median of every cell in a ~2 km window; calling it
    a 250 m estimate claimed a precision it does not have."""
    monkeypatch.setattr(fieldnow, "SOIL_CACHE", tmp_path)

    def soilgrids(request: httpx.Request) -> httpx.Response:
        if "map" not in request.url.params:
            return httpx.Response(503)  # the REST API is down; the map server answers
        return httpx.Response(200, content=_tiff(72), headers={"content-type": "image/tiff"})

    with httpx.Client(transport=httpx.MockTransport(soilgrids)) as c:
        v = fieldnow.soilgrids(20.0, 78.0, client=c)
    assert v["ph"] == 7.2
    assert "250 m" not in v["source"] and "area median ~2 km" in v["source"]


def test_a_satellite_scene_is_dated_by_india_s_calendar(host_on_utc):
    """20:00 UTC on the 1st is 01:30 on the 2nd in India, which is the date
    the farmer and the rest of the app put on it."""
    from app.engine import satellite

    dt = int(datetime(2026, 8, 1, 20, 0, tzinfo=UTC).timestamp())
    rows = satellite.parse_history([{"dt": dt, "cl": 0, "dc": 100, "type": "s2", "data": {"mean": 0.6}}])
    assert rows[0]["on"] == "2026-08-02"


def test_the_greenness_history_starts_at_midnight_in_india(host_on_utc, monkeypatch):
    from datetime import date

    from app.engine import satellite

    asked = {}
    monkeypatch.setattr(satellite, "_cached", lambda key, ttl, fetch: fetch())
    monkeypatch.setattr(satellite, "_get", lambda path, params: asked.update(params) or [])
    satellite.ndvi_series("poly-1", today=date(2026, 8, 31))
    start = datetime(2026, 8, 31) - timedelta(days=satellite.HISTORY_DAYS)
    assert asked["start"] == int(start.replace(tzinfo=clock.IST).timestamp())


# Calls that read a clock other than the app's. Aware ones (datetime.now(UTC))
# are fine for measuring how old a cache file is; a naive one is a time the app
# will store or compare against India's.
_OTHER_CLOCKS = re.compile(
    r"datetime\.now\(\s*\)|date\.today\(\)|func\.now\(\)|utcnow\(|datetime\.fromtimestamp\([^,()]*(\([^()]*\))?[^,()]*\)")


def test_nothing_in_the_app_reads_another_clock():
    found = [f"{p.relative_to(APP.parent)}:{n}: {line.strip()}"
             for p in sorted(APP.rglob("*.py")) if p.name != "clock.py"
             for n, line in enumerate(p.read_text().splitlines(), 1)
             if _OTHER_CLOCKS.search(line.split("#", 1)[0])]
    assert not found, "use app.clock instead:\n" + "\n".join(found)
