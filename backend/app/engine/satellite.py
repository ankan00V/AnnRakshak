# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Crop health from space: NDVI from Sentinel-2 and Landsat 8, and satellite
soil moisture/temperature, per field, via AgroMonitoring (OpenWeather's agro API).

Each farm gets a field polygon (a square of its area around the farm point,
at least MIN_HA — the provider's minimum). From the NDVI history only clear
scenes count (cloud <= MAX_CLOUD, coverage >= MIN_COVERAGE): a cloudy scene's
NDVI is the cloud's, not the crop's.

The early-warning signal is a DROP in the field's mean NDVI between two clear
scenes close in time, while the crop should be green or greening — pests,
disease, water stress and lodging all show up this way before a farmer walks
past the spot. Early growth, grain or pod filling and ripening are excluded:
NDVI is naturally low, or falls as the leaves age, then. Two scenes are only
compared when the same satellite took both: Sentinel-2 reads a field in 10 m
squares and Landsat 8 in 30 m ones, and the same crop reads differently on each.

The provider's image URLs carry our API key, so only numbers ever leave the
server. Cached (Redis/disk) because scenes arrive every few days, not minutes.
"""

from __future__ import annotations

import json
import math
import re
import time
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import httpx

from app import cache
from app.config import AGRO_API_KEY, DATA_DIR
from app import clock

BASE = "https://api.agromonitoring.com/agro/1.0"
MIN_HA = 1.2
MAX_CLOUD = 10
"""Cloud over the scene, %. A field is a few pixels: at 30% a cloud over the
field itself passed as a fall in greenness."""
MIN_COVERAGE = 70
DROP = 0.10           # a fall in mean NDVI this large between two clear scenes...
DROP_WITHIN_DAYS = 20  # ...no more than this far apart is worth a walk
HISTORY_DAYS = 90
NDVI_TTL_S = 12 * 3600
SOIL_TTL_S = 3 * 3600
QUIET_STAGES = {  # NDVI is naturally low (emerging) or falling (filling, ripening) here
    "rice": {"nursery", "grain_filling", "maturity"}, "maize": {"seedling", "grain_filling", "maturity"},
    "cotton": {"emergence", "boll_opening"}, "soybean": {"emergence", "pod_filling", "maturity"},
}
PIXEL_M = {"Sentinel-2": 10, "Landsat 8": 30}
BANDS = [(0.2, "sparse"), (0.4, "low"), (0.6, "moderate"), (9, "dense")]
_FILE_CACHE = DATA_DIR / "satellite"


class SatelliteUnavailable(RuntimeError):
    pass


def configured() -> bool:
    return bool(AGRO_API_KEY)


def square(lat: float, lon: float, area_ha: float) -> dict:
    """GeoJSON square of the farm's area (min MIN_HA) centred on the farm point."""
    half = math.sqrt(max(area_ha, MIN_HA) * 10_000) / 2
    dlat = half / 111_320
    dlon = half / (111_320 * math.cos(math.radians(lat)))
    ring = [[lon - dlon, lat - dlat], [lon + dlon, lat - dlat], [lon + dlon, lat + dlat],
            [lon - dlon, lat + dlat], [lon - dlon, lat - dlat]]
    return {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[
        [round(x, 6), round(y, 6)] for x, y in ring]]}}


def _get(path: str, params: dict, client: httpx.Client | None = None, timeout: float = 45):
    if not AGRO_API_KEY:
        raise SatelliteUnavailable("AGRO_API_KEY is not set")
    own = client is None
    client = client or httpx.Client(timeout=timeout)
    try:
        r = client.get(f"{BASE}{path}", params=params | {"appid": AGRO_API_KEY})
        if r.status_code != 200:
            raise SatelliteUnavailable(f"{path}: HTTP {r.status_code}")
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise SatelliteUnavailable(f"{path}: {type(e).__name__}") from e
    finally:
        if own:
            client.close()


def create_polygon(name: str, lat: float, lon: float, area_ha: float, client: httpx.Client | None = None) -> dict:
    if not AGRO_API_KEY:
        raise SatelliteUnavailable("AGRO_API_KEY is not set")
    own = client is None
    client = client or httpx.Client(timeout=45)
    try:
        r = client.post(f"{BASE}/polygons", params={"appid": AGRO_API_KEY, "duplicated": "true"},
                        json={"name": name, "geo_json": square(lat, lon, area_ha)})
        if r.status_code not in (200, 201):
            raise SatelliteUnavailable(f"polygon: HTTP {r.status_code} {r.text[:120]}")
        return r.json()
    except httpx.HTTPError as e:
        raise SatelliteUnavailable(f"polygon: {type(e).__name__}") from e
    finally:
        if own:
            client.close()


def delete_polygon(polyid: str, client: httpx.Client | None = None) -> None:
    """Take a field polygon off the provider's server. One that is not there
    any more is as good as deleted. A short wait, for a farmer may be at the
    other end of it; what fails is tried again (app.polygons)."""
    if not AGRO_API_KEY:
        raise SatelliteUnavailable("AGRO_API_KEY is not set")
    own = client is None
    client = client or httpx.Client(timeout=5)
    try:
        r = client.delete(f"{BASE}/polygons/{quote(polyid, safe='')}", params={"appid": AGRO_API_KEY})
        if r.status_code not in (200, 202, 204, 404):
            raise SatelliteUnavailable(f"polygon delete: HTTP {r.status_code}")
    except httpx.HTTPError as e:
        raise SatelliteUnavailable(f"polygon delete: {type(e).__name__}") from e
    finally:
        if own:
            client.close()


def forget(polyid: str) -> None:
    """Drop what is cached about one polygon: the files, and the shared cache's
    copy of today's (older days' keys have run out by themselves)."""
    stem = re.sub(r"[^\w-]", "", polyid)
    if stem != polyid:
        return   # no id of the provider's, so nothing was ever saved under it
    for name in (f"sat_ndvi_{stem}_*.json", f"sat_soil_{stem}.json"):
        for f in _FILE_CACHE.glob(name):
            f.unlink(missing_ok=True)
    today = clock.today()
    for key in (f"sat:soil:{polyid}", *(f"sat:ndvi:{polyid}:{today - timedelta(days=n)}" for n in (0, 1))):
        cache.set_json(key, None, 1)


def _cached(key: str, ttl: int, fetch):
    hit = cache.get_json(key)
    if hit is not None:
        return hit
    f = _FILE_CACHE / f"{key.replace(':', '_')}.json"
    if f.exists():
        d = json.loads(f.read_text())
        if time.time() - d["_ts"] < ttl:
            return d["value"]
    value = fetch()
    cache.set_json(key, value, ttl)
    _FILE_CACHE.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"_ts": time.time(), "value": value}))
    return value


def parse_history(rows: list[dict]) -> list[dict]:
    """Clear scenes only, oldest first, one per day (the clearer one wins)."""
    by_day: dict[str, dict] = {}
    for r in rows:
        data = r.get("data") or {}
        if (r.get("cl") or 0) > MAX_CLOUD or (r.get("dc") or 0) < MIN_COVERAGE or data.get("mean") is None:
            continue
        # The day in India: a scene taken after 18:30 UTC is already
        # tomorrow on the farmer's calendar, and on the app's.
        on = clock.from_timestamp(r["dt"]).date().isoformat()
        row = {"on": on, "mean": round(data["mean"], 3), "p25": round(data.get("p25", data["mean"]), 3),
               "p75": round(data.get("p75", data["mean"]), 3),
               "source": {"s2": "Sentinel-2", "l8": "Landsat 8"}.get(r.get("type"), r.get("type") or "satellite"),
               "cloud": r.get("cl")}
        if on not in by_day or row["cloud"] < by_day[on]["cloud"]:
            by_day[on] = row
    return [by_day[k] for k in sorted(by_day)]


def ndvi_series(polyid: str, today: date | None = None) -> list[dict]:
    today = today or clock.today()
    end = int(time.time())
    # Midnight in India. A naive datetime's .timestamp() is read on the host's
    # clock, which moved the window by five and a half hours in the container.
    start = int(datetime.combine(today - timedelta(days=HISTORY_DAYS), datetime.min.time(),
                                 tzinfo=clock.IST).timestamp())
    return _cached(f"sat:ndvi:{polyid}:{today}", NDVI_TTL_S,
                   lambda: parse_history(_get("/ndvi/history", {"polyid": polyid, "start": start, "end": end})))


def soil(polyid: str) -> dict:
    def fetch():
        s = _get("/soil", {"polyid": polyid})
        return {"moisture_pct": round(s["moisture"] * 100, 1), "t0_c": round(s["t0"] - 273.15, 1),
                "t10_c": round(s["t10"] - 273.15, 1),
                "observed_at": datetime.fromtimestamp(s["dt"], UTC).isoformat()}
    return _cached(f"sat:soil:{polyid}", SOIL_TTL_S, fetch)


def band(ndvi: float | None) -> str | None:
    if ndvi is None:
        return None
    return next(k for hi, k in BANDS if ndvi < hi)


def summarize(series: list[dict], crop: str, stage: str, today: date | None = None) -> dict:
    """Latest clear scene, the change since the one before, and whether it is
    a drop worth a notice."""
    if not series:
        return {"available": False}
    last = series[-1]
    # The scene before, from the same satellite: a Landsat field after a
    # Sentinel one is a change of instrument, not of crop.
    prev = next((r for r in reversed(series[:-1]) if r.get("source") == last.get("source")), None)
    change = round(last["mean"] - prev["mean"], 3) if prev else None
    gap = (date.fromisoformat(last["on"]) - date.fromisoformat(prev["on"])).days if prev else None
    quiet = stage in QUIET_STAGES.get(crop, set())
    drop = bool(prev and change is not None and change <= -DROP and gap is not None and gap <= DROP_WITHIN_DAYS
                and not quiet)
    age = ((today or clock.today()) - date.fromisoformat(last["on"])).days
    return {"available": True, "latest": last, "previous": prev, "change": change, "days_between": gap,
            "band": band(last["mean"]), "drop": drop, "quiet_stage": quiet, "age_days": age,
            "sensor": last.get("source"), "pixel_m": PIXEL_M.get(last.get("source")),
            "series": series[-12:]}


def evaluate(summary: dict, now: datetime) -> dict | None:
    """The greenness-drop notice (an agromet-style advisory), or None."""
    if not summary.get("available") or not summary["drop"] or summary["age_days"] > 10:
        return None
    last, prev = summary["latest"], summary["previous"]
    return {"rule": "greenness_drop", "severity": "advice", "category": "crop", "notify": True,
            "key": f"greenness_drop:{last['on']}",
            "values": {"before": prev["mean"], "after": last["mean"], "d1": prev["on"], "d2": last["on"],
                       "source": last["source"]},
            "valid_until": (now + timedelta(days=7)).strftime("%Y-%m-%dT%H:%M")}
