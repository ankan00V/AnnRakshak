# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""No test reaches the internet.

The suite used to make about fifty live calls to Open-Meteo on every run: crop
stage from accumulated warmth, the forecast behind every risk rule, the soil
model on the live walk. They passed because the app swallows a failed fetch,
so on a slow network the run took twenty minutes, and which risk rules fired
depended on that afternoon's real temperatures.

Two layers, installed for every test by conftest.py:

  * Open-Meteo (forecast and archive) answers from here, with a fixed,
    ordinary kharif week: warm, humid, dry. Same numbers on every run, and the
    request is shaped exactly as the app sends it, so the parsing is real.
  * Any other host outside this machine is refused at once, as a dead network
    would refuse it, and the test that tried fails at teardown with the host
    named. A failure the app swallows is still a failure here; a test that
    means to check the offline path says so with @pytest.mark.offline_ok.

Loopback stays open: the test Postgres and Redis live there.
"""

from __future__ import annotations

import ipaddress
import json
import math
import socket
from datetime import date, datetime, timedelta

import httpx

OPEN_METEO_HOSTS = frozenset({"api.open-meteo.com", "archive-api.open-meteo.com"})
LOOPBACK_NAMES = frozenset({"localhost", "testserver", ""})

attempts: list[str] = []
"""Hosts something tried to reach during the current test."""


class NetworkBlocked(ConnectionRefusedError):
    """Raised for a connection outside this machine. An OSError on purpose: the
    app must see the dead network it is written to survive, not a new kind of
    error, while the test still hears about it from `attempts`."""


def _is_local(host: str | None) -> bool:
    if host is None:
        return True
    host = host.strip("[]").lower()
    if host in LOOPBACK_NAMES or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _refuse(host: str) -> None:
    attempts.append(host)
    raise NetworkBlocked(f"tests do not reach the internet ({host})")


# --------------------------------------------------------------------------
# Open-Meteo, as a fixed week
# --------------------------------------------------------------------------

#: An ordinary day in a Vidarbha kharif season, by the variable's prefix.
_DAILY = {
    "temperature_2m_max": 31.5, "temperature_2m_min": 23.5, "apparent_temperature_max": 35.0,
    "relative_humidity_2m_max": 92.0, "relative_humidity_2m_min": 61.0, "relative_humidity_2m_mean": 76.0,
    "precipitation_sum": 0.0, "rain_sum": 0.0, "precipitation_probability_max": 20,
    "precipitation_hours": 0.0, "wind_speed_10m_max": 11.0, "wind_gusts_10m_max": 22.0,
    "wind_direction_10m_dominant": 250, "uv_index_max": 7.5, "sunshine_duration": 28000.0,
    "shortwave_radiation_sum": 19.5, "et0_fao_evapotranspiration": 4.2, "weather_code": 2,
    "temperature_2m_mean": 27.5, "dew_point_2m_mean": 22.0, "leaf_wetness_probability_mean": 30,
    "cloud_cover_mean": 45,
}


def _hourly_value(name: str, hour: int):
    """Warm afternoons, humid nights: a smooth day so hourly rules see a real
    diurnal swing rather than a flat line."""
    swing = math.cos((hour - 15) / 24 * 2 * math.pi)  # +1 at 15:00, -1 at 03:00
    if name.startswith("temperature") or name == "apparent_temperature":
        return round(27.5 + 4.0 * swing, 1)
    if name.startswith("soil_temperature"):
        return round(28.0 + 2.5 * swing, 1)
    if name.startswith("relative_humidity"):
        return round(76.0 - 15.0 * swing)
    if name.startswith("dew_point"):
        return 22.0
    if name.startswith("soil_moisture"):
        return 0.31
    if name == "is_day":
        return int(6 <= hour < 19)
    return {"precipitation": 0.0, "precipitation_probability": 15, "weather_code": 2, "cloud_cover": 45,
            "visibility": 24000.0, "wind_speed_10m": 8.0, "wind_gusts_10m": 17.0, "wind_direction_10m": 250,
            "uv_index": max(0.0, round(8 * swing, 1)), "et0_fao_evapotranspiration": 0.18,
            "pressure_msl": 1006.0, "leaf_wetness_probability": 20}.get(name, 0.0)


def _days(params: httpx.QueryParams, today: date) -> list[date]:
    if params.get("start_date"):
        start = date.fromisoformat(params["start_date"])
        end = date.fromisoformat(params.get("end_date") or today.isoformat())
    else:
        start = today - timedelta(days=int(params.get("past_days") or 0))
        end = today + timedelta(days=max(1, int(params.get("forecast_days") or 7)) - 1)
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _one_place(params: httpx.QueryParams, lat: float, lon: float, now: datetime) -> dict:
    days = _days(params, now.date())
    out: dict = {"latitude": lat, "longitude": lon, "timezone": "Asia/Kolkata", "utc_offset_seconds": 19800}
    if params.get("daily"):
        names = params["daily"].split(",")
        out["daily"] = {"time": [d.isoformat() for d in days]} | {
            n: [_DAILY.get(n, 0.0) for _ in days] for n in names}
        if "sunrise" in names:
            out["daily"]["sunrise"] = [f"{d.isoformat()}T06:02" for d in days]
        if "sunset" in names:
            out["daily"]["sunset"] = [f"{d.isoformat()}T18:41" for d in days]
    if params.get("hourly"):
        names = params["hourly"].split(",")
        hours = [datetime.combine(d, datetime.min.time()) + timedelta(hours=h) for d in days for h in range(24)]
        out["hourly"] = {"time": [h.strftime("%Y-%m-%dT%H:%M") for h in hours]} | {
            n: [_hourly_value(n, h.hour) for h in hours] for n in names}
    if params.get("current"):
        out["current"] = {"time": now.strftime("%Y-%m-%dT%H:%M"), "interval": 900} | {
            n: _hourly_value(n, now.hour) for n in params["current"].split(",")}
    return out


def open_meteo(request: httpx.Request) -> httpx.Response:
    """What Open-Meteo would answer, for one place or a comma-separated batch."""
    from app import clock  # noqa: PLC0415 - the app's own clock, so "today" agrees with the app

    params = request.url.params
    lats = [float(x) for x in str(params.get("latitude", "0")).split(",")]
    lons = [float(x) for x in str(params.get("longitude", "0")).split(",")]
    now = clock.now()
    places = [_one_place(params, la, lo, now) for la, lo in zip(lats, lons)]
    body = places[0] if len(places) == 1 else places
    return httpx.Response(200, content=json.dumps(body).encode(), headers={"content-type": "application/json"},
                          request=request)


# --------------------------------------------------------------------------
# Installing it
# --------------------------------------------------------------------------

def install(monkeypatch) -> None:
    """Route every httpx call made without its own transport through here, and
    refuse any raw socket to a host outside this machine."""
    real_sync = httpx.HTTPTransport.handle_request
    real_async = httpx.AsyncHTTPTransport.handle_async_request

    def sync(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in OPEN_METEO_HOSTS:
            return open_meteo(request)
        if not _is_local(host):
            attempts.append(host)
            raise httpx.ConnectError(f"tests do not reach the internet ({host})", request=request)
        return real_sync(self, request)

    async def asynchronous(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in OPEN_METEO_HOSTS:
            return open_meteo(request)
        if not _is_local(host):
            attempts.append(host)
            raise httpx.ConnectError(f"tests do not reach the internet ({host})", request=request)
        return await real_async(self, request)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", sync)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", asynchronous)

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address[0]):
            _refuse(address[0])
        return real_connect(self, address)

    def connect_ex(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address[0]):
            _refuse(address[0])
        return real_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if isinstance(host, bytes):
            host = host.decode()
        if not _is_local(host):
            _refuse(host)
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
