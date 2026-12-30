# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Daily weather window for a location: the trailing week plus the forecast.

Source chain, first that answers wins, and the answer always says which:
  1. the farm's agro-weather bundle (app.engine.agroweather): Open-Meteo's
     past 7 days + next 7, the same request and the same model run the
     weather screen shows                                source="live"
  2. Open-Meteo archive (last 14 days, no forecast)      source="archive"
     — with the bundle's coming days after it when the bundle is a forecast
     with no past (OpenWeather's)                        source="archive+live"
  3. the last saved window or bundle for this location  source="cache"
     — again with a fresh forecast-only bundle's days   source="cache+live"
An outage raises WeatherUnavailable rather than returning an empty window: an
empty window scores as "not favourable" everywhere, which would silently turn
a failed API call into a calm day.

The window was its own daily Open-Meteo request, cached for twelve hours,
next to the bundle's hourly one cached for thirty minutes: two calls per farm
against a rate-limited quota, and a weather screen whose humidity and whose
"watch for" list could come from different model runs. Now it is read off
the bundle; the archive is only asked when the bundle cannot be had fresh.

A forecast with no past is not a window. OpenWeather, the bundle's fallback
when Open-Meteo is rate-limited, sends only today and the days ahead: taken
as the live window it dropped the trailing week every humid spell and run of
rain is counted over, and overwrote the saved fourteen days with it. A bundle
is the window only when it covers the week behind it (covers_past_week);
otherwise the past comes from the archive, or the last saved window, and the
bundle's coming days are put after it. Only a window that has its past is
ever saved.

A saved window is a record, not a forecast. One older than ALERT_MAX_AGE_H,
or one that stops before today, scores nothing (too_old): a fungal warning
issued today from weather saved weeks ago would be dated today and wrong.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from app.config import (
    WEATHER_CACHE_DIR,
    WEATHER_CACHE_MAX_AGE_H,
    WEATHER_TIMEOUT_S,
)
from app import clock

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
ALERT_MAX_AGE_H = 36
"""How old a window may be and still be scored for warnings."""
PAST_DAYS_NEEDED = 5
"""Days before the fetch, with humidity, that make a bundle a window. Seven is
what Open-Meteo sends; a day or two may lack humidity at the edges, and a
forecast-only bundle has none at all."""
PAST_DAYS_KEPT = 14
"""How far back a saved window's days are put in front of a fresh forecast."""
DAILY = "temperature_2m_max,temperature_2m_min,relative_humidity_2m_max,precipitation_sum"


IST = ZoneInfo("Asia/Kolkata")


class WeatherUnavailable(RuntimeError):
    pass


@dataclass
class Day:
    on: date
    rh_max: float | None
    t_min: float | None
    t_max: float | None
    rain_mm: float | None
    from_sensor: bool = False
    leaf_wetness_h: float | None = None
    """Hours the leaves were wet, from a sensor in this field. No forecast
    carries it — it is the one thing only a device in the canopy can say — so
    it is last, and None everywhere a regional window is all there is."""

    @property
    def t_mean(self) -> float | None:
        if self.t_min is None or self.t_max is None:
            return None
        return (self.t_min + self.t_max) / 2


@dataclass
class Window:
    days: list[Day]
    source: str
    fetched_at: datetime

    def to_json(self) -> dict:
        return {
            "source": self.source,
            "fetched_at": self.fetched_at.isoformat(),
            "days": [{**asdict(d), "on": d.on.isoformat()} for d in self.days],
        }

    @classmethod
    def from_json(cls, data: dict, source: str | None = None) -> Window:
        days = [Day(**{**d, "on": date.fromisoformat(d["on"])}) for d in data["days"]]
        return cls(days, source or data["source"], datetime.fromisoformat(data["fetched_at"]))


def _parse(payload: dict) -> list[Day]:
    d = payload["daily"]
    return [
        Day(date.fromisoformat(t), rh, tmin, tmax, rain)
        for t, tmax, tmin, rh, rain in zip(
            d["time"],
            d["temperature_2m_max"],
            d["temperature_2m_min"],
            d["relative_humidity_2m_max"],
            d["precipitation_sum"],
        )
    ]


def _cache_path(lat: float, lon: float):
    return WEATHER_CACHE_DIR / f"{lat:.2f}_{lon:.2f}.json"


def _read_cache(lat: float, lon: float) -> Window | None:
    p = _cache_path(lat, lon)
    if not p.exists():
        return None
    try:
        return Window.from_json(json.loads(p.read_text()))
    except (ValueError, KeyError):
        return None


def _write_cache(lat: float, lon: float, w: Window) -> None:
    WEATHER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(lat, lon).write_text(json.dumps(w.to_json()))


def window_from_bundle(b: dict) -> Window:
    """The daily window, read off an agro-weather bundle.

    The bundle's days carry temperature and rain (rain already replaced by
    the satellite's where it observed enough of the day); the day's highest
    humidity is the highest of its hours. A day with no humidity hours keeps
    rh_max None, which breaks a run rather than joining one across it."""
    rh: dict[str, float] = {}
    for h in b.get("hours") or []:
        if h.get("rh") is not None and h.get("t"):
            day = h["t"][:10]
            rh[day] = max(rh.get(day, h["rh"]), h["rh"])
    days = [Day(date.fromisoformat(d["on"]), rh.get(d["on"]), d.get("tmin"), d.get("tmax"), d.get("rain"))
            for d in b.get("days") or [] if d.get("on")]
    fetched = datetime.fromisoformat(b["fetched_at"])
    if fetched.tzinfo is None:  # the bundle keeps IST, naive
        fetched = fetched.replace(tzinfo=IST)
    return Window(days, "cache" if b.get("stale") else "live", fetched.astimezone(UTC))


def covers_past_week(window: Window) -> bool:
    """Whether a window has the week before it was fetched, not just what is ahead."""
    fetched_on = window.fetched_at.astimezone(IST).date()
    return sum(1 for d in window.days if d.on < fetched_on and d.rh_max is not None) >= PAST_DAYS_NEEDED


def join(past: Window, ahead: Window, source: str) -> Window:
    """`past`'s days before `ahead` begins, then `ahead`'s, one row per
    calendar day. A day neither has stays in as a gap (no humidity), so a run
    of favourable days is never joined across it. Dated by `ahead`: whether
    it may be warned from is a question about the forecast."""
    first = min(d.on for d in ahead.days)
    keep = first - timedelta(days=PAST_DAYS_KEPT)
    by_day = {d.on: d for d in past.days if keep <= d.on < first} | {d.on: d for d in ahead.days}
    start, end = min(by_day), max(by_day)
    days = [by_day.get(start + timedelta(days=i)) or Day(start + timedelta(days=i), None, None, None, None)
            for i in range((end - start).days + 1)]
    return Window(days, source, ahead.fetched_at)


def too_old(window: Window | None, today: date, now: datetime | None = None) -> bool:
    """Whether a window is too old to warn anybody from."""
    if window is None or not window.days:
        return True
    now = now or datetime.now(UTC)
    fetched = window.fetched_at
    if fetched is not None:
        if fetched.tzinfo is None:
            fetched = fetched.replace(tzinfo=UTC)
        if now - fetched > timedelta(hours=ALERT_MAX_AGE_H):
            return True
    return max(d.on for d in window.days) < today


def saved_window(lat: float, lon: float) -> Window | None:
    """What was last read for this spot, without going to the network for it:
    for a screen that can do without the weather sooner than wait for it."""
    return _read_cache(round(lat, 2), round(lon, 2))


def fetch_window(lat: float, lon: float, *, client: httpx.Client | None = None) -> Window:
    from app.engine import agroweather  # noqa: PLC0415  agroweather's satellite rain reaches the database

    lat, lon = round(lat, 2), round(lon, 2)
    cached = _read_cache(lat, lon)
    now = datetime.now(UTC)
    saved = ahead = None
    try:
        b = agroweather.bundle(lat, lon, client=client)
        w = window_from_bundle(b)
        if any(d.rh_max is not None for d in w.days):
            if covers_past_week(w):
                if not b.get("stale"):
                    _write_cache(lat, lon, w)
                    return w
                saved = w
            elif not b.get("stale"):
                ahead = w  # a forecast with no past (OpenWeather): the week behind it comes from below
    except (agroweather.AgroWeatherUnavailable, KeyError, ValueError, TypeError):
        pass

    own = client is None
    client = client or httpx.Client(timeout=WEATHER_TIMEOUT_S)
    try:
        try:
            r = client.get(
                ARCHIVE_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "daily": DAILY,
                    "timezone": "Asia/Kolkata",
                    "start_date": (clock.today() - timedelta(days=13)).isoformat(),
                    "end_date": clock.today().isoformat(),
                },
            )
            payload = r.json()
            if r.status_code == 200 and not payload.get("error"):
                # A day the model has no humidity for stays in the window, as a
                # gap: dropped, its neighbours became list neighbours and a run
                # of favourable days was joined straight across the hole.
                days = _parse(payload)
                if any(d.rh_max is not None for d in days):
                    w = Window(days, "archive", now)
                    if ahead is not None:
                        w = join(w, ahead, "archive+live")
                    _write_cache(lat, lon, w)
                    return w
        except (httpx.HTTPError, ValueError, KeyError):
            pass
    finally:
        if own:
            client.close()

    newest = max((x for x in (saved, cached) if x is not None), key=lambda x: x.fetched_at, default=None)
    if ahead is not None:
        # The forecast is fresh; only its past is missing, and the last saved
        # window has it. Not saved: the saved window is the only full record.
        return join(newest, ahead, "cache+live") if newest else ahead
    if newest:
        return Window(newest.days, "cache", newest.fetched_at)
    raise WeatherUnavailable(f"no weather for {lat},{lon}: live, archive and cache all failed")


def fetch_month_rain(lat: float, lon: float, *, client: httpx.Client | None = None) -> dict | None:
    """Rain from the 1st of this month to today (archive API), cached like the
    window. Returns None rather than a guess when nothing answers."""
    lat, lon = round(lat, 2), round(lon, 2)
    today = clock.today()
    p = WEATHER_CACHE_DIR / f"month_{lat:.2f}_{lon:.2f}.json"
    now = datetime.now(UTC)
    cached = None
    if p.exists():
        try:
            cached = json.loads(p.read_text())
        except ValueError:
            cached = None
    if cached and cached["month"] == today.strftime("%Y-%m") and \
            now - datetime.fromisoformat(cached["fetched_at"]) < timedelta(hours=WEATHER_CACHE_MAX_AGE_H):
        return cached
    own = client is None
    client = client or httpx.Client(timeout=WEATHER_TIMEOUT_S)
    try:
        r = client.get(ARCHIVE_URL, params={
            "latitude": lat, "longitude": lon, "daily": "precipitation_sum", "timezone": "Asia/Kolkata",
            "start_date": today.replace(day=1).isoformat(), "end_date": today.isoformat(),
        })
        payload = r.json()
        vals = [v for v in payload["daily"]["precipitation_sum"] if v is not None]
        if r.status_code != 200 or not vals:
            raise ValueError("no data")
        out = {"month": today.strftime("%Y-%m"), "rain_mm": round(sum(vals), 1), "days": len(vals),
               "fetched_at": now.isoformat(), "source": "archive"}
        WEATHER_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out))
        return out
    except (httpx.HTTPError, ValueError, KeyError):
        if cached and cached["month"] == today.strftime("%Y-%m"):
            return cached | {"source": "cache"}
        return None
    finally:
        if own:
            client.close()


def merge_rain(window: Window, observed: dict[date, float]) -> Window:
    """Past days' rain as the satellite observed it (app.mosdac), in place of the
    model's estimate. Only rain: temperature and humidity stay as they were."""
    if not observed:
        return window
    days = [Day(d.on, d.rh_max, d.t_min, d.t_max, observed[d.on], d.from_sensor)
            if d.on in observed and not d.from_sensor else d for d in window.days]
    return Window(days, window.source, window.fetched_at)


def merge_sensor(window: Window, readings: list[dict]) -> Window:
    """In-field sensor days replace the regional value for that day."""
    by_day = {r["on"]: r for r in readings}
    days = []
    for d in window.days:
        s = by_day.pop(d.on, None)
        if s:
            days.append(
                Day(
                    d.on,
                    s.get("rh_max", d.rh_max) if s.get("rh_max") is not None else d.rh_max,
                    s.get("t_min") if s.get("t_min") is not None else d.t_min,
                    s.get("t_max") if s.get("t_max") is not None else d.t_max,
                    s.get("rain_mm") if s.get("rain_mm") is not None else d.rain_mm,
                    from_sensor=True,
                    leaf_wetness_h=s.get("leaf_wetness_h"),
                )
            )
        else:
            days.append(d)
    for on, s in sorted(by_day.items()):
        days.append(Day(on, s.get("rh_max"), s.get("t_min"), s.get("t_max"), s.get("rain_mm"), True,
                        leaf_wetness_h=s.get("leaf_wetness_h")))
    days.sort(key=lambda d: d.on)
    return Window(days, window.source, window.fetched_at)
