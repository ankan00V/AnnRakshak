# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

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
import threading
import time
import unicodedata
from contextlib import contextmanager
from functools import lru_cache

import httpx

from app import cache, names
from app.config import GEOCODER_CONTACT, KB_DIR, PUBLIC_APP_URL

TIMEOUT_S = 3.0
"""Per upstream call. These run on the server's worker threads, the same ones
that answer sign-in and diagnosis, and a lookup is a convenience the farmer
can type past: a slow geocoder is given up on rather than waited for."""
CACHE_DAYS = 30
MISS_CACHE_S = 15 * 60
"""How long "nobody knows this point" is remembered. A miss used to be asked
again on every request, so a stream of made-up coordinates went upstream every
time; long enough to stop that, short enough that an outage heals itself."""
INDIA = (6.0, 37.6, 68.0, 97.5)
"""(south, north, west, east) in degrees: a box around India and its islands.
Nothing outside it can be a field here, so nothing outside it is looked up."""
UPSTREAM_AT_ONCE = 4
"""Lookups this process has in flight at once, across every caller."""
UPSTREAM_PER_MINUTE = 60
"""Lookups a minute across every instance (cache.hit, shared through Redis):
the free services these go to ask for about one a second, and an address
banned by them is a sign-up form with no place names for anybody."""
UA = f"AnnRakshak/1.0 (crop advisory for farmers; {PUBLIC_APP_URL}; {GEOCODER_CONTACT})"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"

POINT_DECIMALS = 3
"""How much of a point leaves the server: three decimals is about 110 m."""
NOMINATIM_EVERY_S = 1.0
"""Nominatim's usage policy: at most one request a second, per application."""
NOMINATIM_PER_ASKER = 6
"""Points a minute one asker (an address, an account) may have put to Nominatim.
There is one turn a second for everybody, so without this one visitor in a
loop took every turn. A farmer finding their field asks once or twice."""
NOMINATIM_WAIT_S = 2.0
"""How long a farmer moving their own field waits for the turn (reverse, `patient`)."""
SEARCHES_PER_ASKER = 20
"""Village names a minute one asker may have looked up outside: a form asks as
the farmer types, and nobody types twenty. UPSTREAM_PER_MINUTE is everybody's,
sign-up included, and one address used to be able to spend it alone."""

PLACE_LIMITS = {"state": 60, "district": 60, "taluka": 80, "village": 80}
"""How long a place name may be before this app cannot keep it.

These mirror the Farm columns, and test_column_widths pins them together so
the two cannot drift. Nothing bounds what a geocoder returns, and a farmer who
confirms their field's position has `reverse()`'s answer written straight into
those columns, so one long name was a failed write on the farmer's own screen.
A name that does not fit is dropped rather than cut: half a village's name is
a different village, and the field it would fill already holds either the
farmer's own answer or nothing. So is a village the forms would refuse
("Ward No. 5", app.names): it is what the geocoder calls the spot, and the
farmer types their own.
"""


def _fits(kind: str, name: str | None) -> str | None:
    name = (name or "").strip()
    if kind in ("village", "taluka") and not names.is_village(name):
        return None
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


@lru_cache(maxsize=1)
def _official() -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """(normalised state -> its name, normalised district -> (state, name))."""
    return ({_norm(s): s for s in places()},
            {_norm(d["name"]): (s, d["name"]) for s, v in places().items() for d in v["districts"]})


def _names_in(state: str) -> set[str]:
    return {d["name"] for d in places()[state]["districts"]}


def is_official(name: str | None) -> bool:
    """Whether this is a state or a district exactly as the Government's list
    has it. Any other name was typed by somebody (assistant.people)."""
    states, districts = _official()
    return name is not None and (states.get(_norm(name)) == name or districts.get(_norm(name), ("", ""))[1] == name)


def checked_district(state: str | None, district: str | None) -> tuple[str | None, str | None] | None:
    """match_district, or None when the district or the state is neither on the
    Government's list (backend/kb/india_districts.json) nor a plausible name
    for a place.

    A typed district is allowed on purpose -- one created since the list was
    published is still a real place -- but it is free text that ends up in an
    officer's weekly CSV, on every screen that names the field and in what
    Darpan is told, so it follows the same rule as a village (names.is_village):
    letters only, short, and no pesticide or amount. "Spray 50 ml
    Monocrotophos" was once a district."""
    state, district = match_district((state or "").strip() or None, (district or "").strip() or None)
    states, districts = _official()
    hit = districts.get(_norm(district))
    if hit is not None:
        # The Government's spelling, and its state when the one given is none
        # the list has: a field added without a state, or with one mistyped,
        # still files under the right district.
        return (state, district) if state in places() and district in _names_in(state) \
            else (states.get(_norm(state)) or hit[0], hit[1])
    if not names.is_village(district) or len(district or "") > PLACE_LIMITS["district"]:
        return None
    if state is not None and state not in places() and not names.is_village(state):
        return None
    return state, district


def in_india(lat: float, lon: float) -> bool:
    south, north, west, east = INDIA
    return south <= lat <= north and west <= lon <= east


_slots = threading.BoundedSemaphore(UPSTREAM_AT_ONCE)


@contextmanager
def _upstream():
    """Room for one lookup: True inside the block when there is, False when
    the process already has UPSTREAM_AT_ONCE in flight or the minute's
    UPSTREAM_PER_MINUTE are spent.

    The routes that ask are open to anyone, and each lookup used to hold a
    worker thread for up to sixteen seconds; enough of them at once and
    sign-in, diagnosis and every other request waited behind a geocoder. So no
    lookup waits for room, not even briefly: a burst of them waiting half a
    second each was still every worker, for half a second. One that finds no
    room is not made -- the farmer types the place -- and is not remembered as
    a miss, so it is asked properly next time."""
    if not _slots.acquire(blocking=False):
        yield False
        return
    try:
        yield cache.hit("geo:upstream", 60) <= UPSTREAM_PER_MINUTE
    finally:
        _slots.release()


def _cached(key: str, fetch) -> dict | list | None:
    """fetch() once per key. Its answer is kept for CACHE_DAYS; an empty one
    ({} or [], nothing found) for MISS_CACHE_S; None, meaning it never asked,
    not at all."""
    hit = cache.get_json(key)
    if hit is not None:
        return hit
    out = fetch()
    if out is not None:
        cache.set_json(key, out, ttl_s=CACHE_DAYS * 86400 if out else MISS_CACHE_S)
    return out


def coarse(lat: float, lon: float) -> tuple[float, float]:
    """A point as far as anyone outside this server needs it: the village."""
    return round(lat, POINT_DECIMALS), round(lon, POINT_DECIMALS)


def _snapped(out: dict, source: str) -> dict:
    state, district = match_district(out.get("state"), out.get("district"))
    return {"state": _fits("state", state), "district": _fits("district", district),
            "village": _fits("village", out.get("village")), "source": source}


def _spare(kind: str, asker: str | None, per_minute: int) -> bool:
    """Whether this asker still has lookups of this kind left this minute.
    None is nobody in particular: an address that is only the proxy's or the
    tunnel's (limits.place) would be one allowance for every visitor."""
    return asker is None or cache.hit(f"geo:{kind}:{asker}", 60) <= per_minute


_patient = threading.BoundedSemaphore(2)
"""Who may sleep through somebody else's turn: two of the server's workers,
never more, whatever arrives."""


def _nominatim_turn(patient: bool, asker: str | None = None) -> bool:
    """This application's one Nominatim request a second, if it is free; for a
    `patient` caller, if it comes free within NOMINATIM_WAIT_S. One asker waits
    once at a time: with two places to wait in, one farmer moving two fields
    together would otherwise have both."""
    if cache.claim("nominatim", NOMINATIM_EVERY_S):
        return True
    if not patient or (asker and not cache.claim(f"geo-patient:{asker}", NOMINATIM_WAIT_S)):
        return False
    if not _patient.acquire(blocking=False):
        return False
    try:
        deadline = time.monotonic() + NOMINATIM_WAIT_S
        while time.monotonic() < deadline:
            time.sleep(0.1)
            if cache.claim("nominatim", NOMINATIM_EVERY_S):
                return True
        return False
    finally:
        _patient.release()


def reverse(lat: float, lon: float, found: dict | None = None, *, asker: str | None = None,
            patient: bool = False) -> dict | None:
    """{'state', 'district', 'village', 'source'} at a point, or None if no
    service answers.

    A point outside India is answered at once and asked of nobody: nothing
    there can be a field here.

    `found` is what the farmer's browser already got from BigDataCloud for this
    point. It is matched to the official names and not cached: it came from a
    visitor, and a cache shared by everyone must hold only what this server
    asked for itself.

    Otherwise the point is rounded to a village (coarse) before it is asked,
    which is also what keeps every jiggle of a phone's GPS from being a fresh
    upstream call. The lookup needs Nominatim's one turn a second and room among
    this process's lookups (_upstream), and `asker` some of their own
    allowance; without any of them it is answered at once with nothing, and not
    remembered, so it is asked properly next time. It used to wait up to two
    seconds for the turn, asleep in one of the workers every other request
    needs, and a burst of forty made-up points stopped the server for that
    long. `patient` still waits, for the one signed-in caller with no form to
    fall back on, and for two of them at a time at most (_patient). A point
    nobody knows is remembered briefly as a miss (MISS_CACHE_S)."""
    if not in_india(lat, lon):
        return None
    if found and any((found.get(k) or "").strip() for k in ("state", "district", "village")):
        return _snapped(found, "bigdatacloud")
    lat, lon = coarse(lat, lon)

    def fetch() -> dict | None:
        # The turn first: one that is not to be had must not use up any of the
        # minute's lookups, which village search and sign-up draw on as well.
        if not _spare("osm", asker, NOMINATIM_PER_ASKER) or not _nominatim_turn(patient, asker):
            return None
        with _upstream() as room:
            if not room:
                return None
            with httpx.Client(timeout=TIMEOUT_S, headers={"User-Agent": UA}) as c:
                out = _nominatim(c, lat, lon)
        return _snapped(out, "osm") if out else {}

    return _cached(f"geo:rev:{lat},{lon}", fetch) or None  # type: ignore[return-value]


def _nominatim(c: httpx.Client, lat: float, lon: float) -> dict | None:
    try:
        params = {"lat": lat, "lon": lon, "format": "json", "zoom": 12, "accept-language": "en"}
        if "@" in GEOCODER_CONTACT:  # the parameter is for an address; a page's URL is in the User-Agent
            params["email"] = GEOCODER_CONTACT
        r = c.get(NOMINATIM_URL, params=params)
        a = (r.json() if r.status_code == 200 else {}).get("address") or {}
    except (httpx.HTTPError, ValueError):
        return None
    if a.get("country_code") != "in":
        return None
    return {"state": a.get("state"), "district": a.get("state_district") or a.get("county"),
            "village": a.get("village") or a.get("town") or a.get("city") or a.get("suburb")}


def search(q: str, limit: int = 8, *, asker: str | None = None) -> list[dict]:
    """Villages and towns in India matching what the farmer typed:
    [{'name', 'taluka', 'district', 'state', 'lat', 'lon'}]."""
    q = " ".join((q or "").split())
    if len(q) < 3:
        return []

    def fetch() -> list[dict] | None:
        if not _spare("search", asker, SEARCHES_PER_ASKER):
            return None
        with _upstream() as room:
            if not room:
                return None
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


def locate(state: str | None, district: str | None, village: str | None = None, *,
           asker: str) -> dict | None:
    """Coordinates for a place the farmer typed, most specific first. None when
    nothing answers — the app then has to ask for the location itself.

    `asker` is whoever this is for, an account or a proved number, and every
    caller has to say: each place is up to three searches out of the minute's
    UPSTREAM_PER_MINUTE, which is everybody's."""
    for q in ([f"{village}, {district}" if village and district else village,
               f"{district}, {state}" if district and state else district, state]):
        for hit in search(q or "", limit=8, asker=asker):
            if state and hit["state"] and _norm(hit["state"]) != _norm(state):
                continue
            if hit["lat"] is not None:
                return {"lat": hit["lat"], "lon": hit["lon"], "state": hit["state"] or state,
                        "district": hit["district"] or district, "matched": hit["name"]}
    return None
