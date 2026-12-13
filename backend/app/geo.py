"""Where the farm is, anywhere in India.

Three things the sign-up screen needs:

  places()             every state and district, from the Government's Local
                       Government Directory (backend/kb/india_districts.json)
  reverse(lat, lon)    the state, district and village at a point — so a farmer
                       standing in the field taps once and the form fills itself
  locate(state, ...)   coordinates for a place typed by hand, because the
                       weather, the spray window and the outbreak radius are all
                       read at a point, not at a district name

The two network lookups are best-effort: on any failure the farmer simply fills
the form in themselves, which is why nothing here raises.

Whose services these are, and on what terms. A point is a farmer's doorstep, so
it leaves this server rounded to three decimals (about 110 m: a village, not a
house), which is also the precision the answer is cached at. BigDataCloud's free
reverse geocoder is meant to be called from the visitor's own browser, so the
browser calls it (frontend lib/geocode.ts) and hands this module the names it
got, to be matched to the Government's list here. When that gives nothing, the
server asks OpenStreetMap's Nominatim, whose policy is one request a second for
the whole application, an identifying User-Agent with a way to reach us, and
credit wherever its answer is shown: `claim` keeps the first across every
server, GEOCODER_CONTACT the second, and the answer says `source: "osm"` so the
screen can give the third.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from functools import lru_cache

import httpx

from app import cache
from app.config import GEOCODER_CONTACT, KB_DIR, PUBLIC_APP_URL

TIMEOUT_S = 8.0
CACHE_DAYS = 30
UA = f"AnnRakshak/1.0 (crop advisory for farmers; {PUBLIC_APP_URL}; {GEOCODER_CONTACT})"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"

POINT_DECIMALS = 3
"""How much of a point leaves the server: three decimals is about 110 m."""
NOMINATIM_EVERY_S = 1.0
"""Nominatim's usage policy: at most one request a second, per application."""
NOMINATIM_WAIT_S = 2.0
"""How long a farmer's lookup waits for Nominatim's turn before going without.
The form is still there to fill by hand; a request held longer holds a server
worker that other farmers are waiting on."""

PLACE_LIMITS = {"state": 60, "district": 60, "taluka": 80, "village": 80}
"""How long a place name may be before this app cannot keep it.

These mirror the Farm columns, and test_column_widths pins them together so
the two cannot drift. Nothing bounds what a geocoder returns, and a farmer who
confirms their field's position has `reverse()`'s answer written straight into
those columns, so one long name was a failed write on the farmer's own screen.
A name that does not fit is dropped rather than cut: half a village's name is
a different village, and the field it would fill already holds either the
farmer's own answer or nothing.
"""


def _fits(kind: str, name: str | None) -> str | None:
    name = (name or "").strip()
    return name if name and len(name) <= PLACE_LIMITS[kind] else None


@lru_cache(maxsize=1)
def places() -> dict:
    """{state: {"districts": [{"name", "local"}]}} — 785 districts, as the
    Government of India publishes them."""
    data = json.loads((KB_DIR / "india_districts.json").read_text(encoding="utf-8"))
    return {s: {"districts": [{"name": d["name"], "local": d["local"]} for d in v["districts"]]}
            for s, v in data["states"].items()}


def states_of(districts: list[str] | None) -> list[str]:
    """The states a set of districts belongs to, in the Government's spelling.

    An officer's patch is recorded as districts, but the sentence a console
    writes about them is a state: "Crop-health surveillance · Punjab". That
    line used to read Maharashtra for everyone.
    """
    if not districts:
        return []
    want = {_norm(d) for d in districts}
    return sorted({state for state, v in places().items()
                   if any(_norm(d["name"]) in want for d in v["districts"])})


def _norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return re.sub(r"[^a-z]", "", s.replace("district", ""))


def match_district(state: str | None, district: str | None) -> tuple[str | None, str | None]:
    """A state and district from any source, snapped to the official names when
    they match; otherwise returned as given (a new district, or a spelling we
    don't know, is still a real place)."""
    all_places = places()
    state_hit = next((s for s in all_places if _norm(s) == _norm(state)), None)
    if state_hit is None:
        return (state or None), (district or None)
    hit = next((d["name"] for d in all_places[state_hit]["districts"] if _norm(d["name"]) == _norm(district)), None)
    return state_hit, hit or (district or None)


def _cached(key: str, fetch) -> dict | list | None:
    hit = cache.get_json(key)
    if hit is not None:
        return hit
    out = fetch()
    if out:
        cache.set_json(key, out, ttl_s=CACHE_DAYS * 86400)
    return out


def coarse(lat: float, lon: float) -> tuple[float, float]:
    """A point as far as anyone outside this server needs it: the village."""
    return round(lat, POINT_DECIMALS), round(lon, POINT_DECIMALS)


def _snapped(out: dict, source: str) -> dict:
    state, district = match_district(out.get("state"), out.get("district"))
    return {"state": _fits("state", state), "district": _fits("district", district),
            "village": _fits("village", out.get("village")), "source": source}


def reverse(lat: float, lon: float, found: dict | None = None) -> dict | None:
    """{'state', 'district', 'village', 'source'} at a point, or None if no
    service answers.

    `found` is what the farmer's browser already got from BigDataCloud for this
    point. It is matched to the official names and not cached: it came from a
    visitor, and a cache shared by everyone must hold only what this server
    asked for itself."""
    if found and any((found.get(k) or "").strip() for k in ("state", "district", "village")):
        return _snapped(found, "bigdatacloud")
    lat, lon = coarse(lat, lon)

    def fetch() -> dict | None:
        if not _nominatim_turn():
            return None
        with httpx.Client(timeout=TIMEOUT_S, headers={"User-Agent": UA}) as c:
            out = _nominatim(c, lat, lon)
        return _snapped(out, "osm") if out else None

    return _cached(f"geo:rev:{lat},{lon}", fetch)  # type: ignore[return-value]


def _nominatim_turn() -> bool:
    """Wait, briefly, for this application's one Nominatim request a second."""
    deadline = time.monotonic() + NOMINATIM_WAIT_S
    while not cache.claim("nominatim", NOMINATIM_EVERY_S):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def _nominatim(c: httpx.Client, lat: float, lon: float) -> dict | None:
    try:
        r = c.get(NOMINATIM_URL, params={"lat": lat, "lon": lon, "format": "json", "zoom": 12,
                                         "accept-language": "en", "email": GEOCODER_CONTACT})
        a = (r.json() if r.status_code == 200 else {}).get("address") or {}
    except (httpx.HTTPError, ValueError):
        return None
    if a.get("country_code") != "in":
        return None
    return {"state": a.get("state"), "district": a.get("state_district") or a.get("county"),
            "village": a.get("village") or a.get("town") or a.get("city") or a.get("suburb")}


def search(q: str, limit: int = 8) -> list[dict]:
    """Villages and towns in India matching what the farmer typed:
    [{'name', 'taluka', 'district', 'state', 'lat', 'lon'}]."""
    q = " ".join((q or "").split())
    if len(q) < 3:
        return []

    def fetch() -> list[dict]:
        try:
            with httpx.Client(timeout=TIMEOUT_S, headers={"User-Agent": UA}) as c:
                r = c.get(SEARCH_URL, params={"name": q, "count": 20, "language": "en", "format": "json"})
            results = (r.json() if r.status_code == 200 else {}).get("results") or []
        except (httpx.HTTPError, ValueError):
            return []
        out = []
        for x in results:
            if x.get("country_code") != "IN":
                continue
            state, district = match_district(x.get("admin1"), x.get("admin2"))
            name = _fits("village", x.get("name"))
            if name is None:
                continue  # a place the farmer could pick but the form could not accept
            out.append({"name": name, "taluka": _fits("taluka", x.get("admin3")),
                        "district": _fits("district", district), "state": _fits("state", state),
                        "lat": x.get("latitude"), "lon": x.get("longitude")})
        return out[:limit]

    return _cached(f"geo:q:{q.lower()}", fetch) or []  # type: ignore[return-value]


def locate(state: str | None, district: str | None, village: str | None = None) -> dict | None:
    """Coordinates for a place the farmer typed, most specific first. None when
    nothing answers — the app then has to ask for the location itself."""
    for q in ([f"{village}, {district}" if village and district else village,
               f"{district}, {state}" if district and state else district, state]):
        for hit in search(q or "", limit=8):
            if state and hit["state"] and _norm(hit["state"]) != _norm(state):
                continue
            if hit["lat"] is not None:
                return {"lat": hit["lat"], "lon": hit["lon"], "state": hit["state"] or state,
                        "district": hit["district"] or district, "matched": hit["name"]}
    return None
