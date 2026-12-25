# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""When this crop will actually be ready — from heat, not from the calendar.

A crop does not mature on a number of days. It matures on accumulated warmth,
which is why the same variety is cut three weeks apart in a cold year and a hot
one, and why a flat "rice is 160 days" is a guess dressed up as a number. This
predicts the harvest from the heat that has actually fallen on *this* field,
using the growing-degree-day model every agronomy department uses:

    GDD for a day = max(0, (min(Tmax, cap) + max(Tmin, base)) / 2 - base)

summed from sowing. Each crop has a base below which it does not develop and a
total it needs to reach maturity, both authored in the knowledge base. The day
that total is reached is the harvest.

Three bases, in order of how much they are worth:

  observed   the satellite saw the canopy collapse — the crop is off, or down
  thermal    computed from this field's own daily temperatures
  calendar   no weather to be had, so the crop's typical duration

Nothing here is allowed to be clever beyond its evidence. A thermal prediction
is clamped to the crop calendar's own range, so a broken temperature series
cannot announce that rice was ready in forty days, and the farmer's answer
overrides all three — they are standing in the field and we are not.

The read path never goes to the network. Predictions are served from the cache
the daily sweep warms; a farm with no cached series yet falls back to the
calendar rather than making a farmer wait on an HTTP call.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx

from app.config import WEATHER_CACHE_DIR
from app import clock

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DAILY = "temperature_2m_min,temperature_2m_max"
TIMEOUT_S = 20.0

#: How long a cached season series stays fresh. A day's warmth does not change
#: once it has happened, so only the tail is ever stale.
CACHE_MAX_AGE_H = 20

#: Days after the predicted harvest before a field that nobody has spoken for
#: is treated as gone quiet. Long enough to cover a wet week and a late
#: contractor, short enough that the field does not count as growing for ever.
HARVEST_GRACE_DAYS = 21

#: Temperature above which a crop stops developing faster. The modified GDD
#: method caps the day's maximum at it (and raises the minimum to the base)
#: before averaging; without a cap a 44°C May inflates the sum and the
#: prediction arrives early. Capping the *mean* instead almost never binds:
#: a 44/30 day has a mean of 37 and lost two degree-days, not five.
DEFAULT_CAP_C = 35.0

Series = dict[date, tuple[float, float]]
"""Each day's (minimum, maximum) temperature."""

CACHE_DIR = WEATHER_CACHE_DIR / "season"


@dataclass(frozen=True)
class Harvest:
    """The day this field's crop is expected off, and how much that is worth."""

    on: date
    basis: str          # 'observed' | 'thermal' | 'calendar'
    gdd: float | None = None
    gdd_target: float | None = None
    days_counted: int = 0

    @property
    def confidence(self) -> str:
        if self.basis == "observed":
            return "high"
        if self.basis == "calendar":
            return "low"
        return "high" if self.days_counted >= 30 else "medium"

    def to_json(self) -> dict:
        return {"on": self.on.isoformat(), "basis": self.basis, "confidence": self.confidence,
                "gdd": round(self.gdd) if self.gdd is not None else None,
                "gdd_target": self.gdd_target}


def _cache_path(lat: float, lon: float, start: date) -> "object":
    return CACHE_DIR / f"{lat:.2f}_{lon:.2f}_{start.isoformat()}.json"


def read_series(lat: float, lon: float, start: date) -> Series | None:
    """Daily (min, max) temperatures from `start`, as far as the cache has them.

    A cache written before the minimum and maximum were kept holds only each
    day's mean; it reads as a day that was the mean all day, until the next
    sweep replaces it."""
    p = _cache_path(round(lat, 2), round(lon, 2), start)
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text())
        if "days" in raw:
            return {date.fromisoformat(k): (float(v[0]), float(v[1])) for k, v in raw["days"].items()}
        return {date.fromisoformat(k): (float(v), float(v)) for k, v in raw["means"].items()}
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def _fresh(lat: float, lon: float, start: date) -> bool:
    p = _cache_path(round(lat, 2), round(lon, 2), start)
    if not p.exists():
        return False
    try:
        at = datetime.fromisoformat(json.loads(p.read_text())["fetched_at"])
    except (ValueError, KeyError, TypeError):
        return False
    return datetime.now(UTC) - at < timedelta(hours=CACHE_MAX_AGE_H)


def fetch_series(lat: float, lon: float, start: date, *, today: date | None = None,
                 client: httpx.Client | None = None) -> Series | None:
    """Daily (min, max) temperatures from sowing to today, cached on disk.

    One call per field per day, and the answer is reused by every read until
    tomorrow. Open-Meteo's archive lags a few days, so the recent tail comes
    from the forecast endpoint's past days; a gap in the middle is simply a day
    that contributes nothing, which is honest — we never invent warmth.
    """
    lat, lon = round(lat, 2), round(lon, 2)
    today = today or clock.today()
    if _fresh(lat, lon, start):
        return read_series(lat, lon, start)

    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT_S)
    days: Series = {}
    try:
        for url, params in (
            (ARCHIVE_URL, {"start_date": start.isoformat(), "end_date": today.isoformat()}),
            (FORECAST_URL, {"past_days": 92, "forecast_days": 1}),
        ):
            try:
                r = client.get(url, params={"latitude": lat, "longitude": lon, "daily": DAILY,
                                            "timezone": "Asia/Kolkata", **params})
                payload = r.json()
                if r.status_code != 200 or payload.get("error"):
                    continue
                d = payload["daily"]
                for on, lo, hi in zip(d["time"], d["temperature_2m_min"], d["temperature_2m_max"], strict=False):
                    if lo is None or hi is None:
                        continue
                    day = date.fromisoformat(on)
                    if start <= day <= today:
                        days[day] = (lo, hi)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                continue
    finally:
        if own:
            client.close()

    if not days:
        return read_series(lat, lon, start)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _cache_path(lat, lon, start).write_text(json.dumps({
        "fetched_at": datetime.now(UTC).isoformat(),
        "days": {d.isoformat(): [round(lo, 2), round(hi, 2)] for d, (lo, hi) in sorted(days.items())},
    }))
    return days


def day_gdd(lo: float, hi: float, base: float, cap: float = DEFAULT_CAP_C) -> float:
    """One day's degree-days by the modified method: both temperatures held
    between the base and the cap, then averaged."""
    return max(0.0, (min(hi, cap) + min(max(lo, base), cap)) / 2 - base)


def gdd(days: Series, base: float, cap: float = DEFAULT_CAP_C) -> float:
    """Accumulated growing degree days over the series."""
    return sum(day_gdd(lo, hi, base, cap) for lo, hi in days.values())


def _as_date(on) -> date | None:
    """A scene's date, whether the cache wrote it as text or a caller passed
    a date. The satellite cache stores ISO strings; comparing one with a date
    raised, and the caller swallowed the error, so the observed harvest basis
    never ran in production."""
    if isinstance(on, datetime):
        return on.date()
    if isinstance(on, date):
        return on
    try:
        return date.fromisoformat(str(on)[:10]) if on else None
    except ValueError:
        return None


def _senesced(ndvi: list[dict], sown: date, earliest: date | None = None) -> date | None:
    """The day the canopy collapsed, if the satellite watched it happen.

    A standing crop holds a high NDVI and then falls away as it ripens; a cut
    field falls off a cliff. A sustained drop to below 55% of this season's
    peak, with the peak itself high enough to have been a real canopy, is the
    closest thing to watching the harvest.

    Only after the peak, and never before the crop calendar's earliest
    maturity (`earliest`): the scenes before a crop has grown are low too.
    Looking from the start of the season found the bare field of emergence —
    or a rice paddy flooded at transplanting — and called it the harvest.
    """
    rows = sorted(((d, r["mean"]) for r in ndvi
                   if (d := _as_date(r.get("on"))) is not None and r.get("mean") is not None),
                  key=lambda x: x[0])
    rows = [(d, m) for d, m in rows if d >= sown]
    if len(rows) < 4:
        return None
    top = max(range(len(rows)), key=lambda i: rows[i][1])
    peak = rows[top][1]
    if peak < 0.45:
        return None
    after = rows[top + 1:]
    for (on, mean), (_, nxt) in zip(after, after[1:], strict=False):
        if earliest is not None and on < earliest:
            continue
        if mean < peak * 0.55 and nxt < peak * 0.55:
            return on
    return None


def earliest_harvest(crop: dict, sown: date) -> date:
    """The first day the crop calendar has this crop mature (its last stage)."""
    return sown + timedelta(days=crop["stages"][-1]["das"][0])


def predict(kb, farm, *, today: date | None = None, allow_fetch: bool = False,
            ndvi: list[dict] | None = None) -> Harvest:
    """When this field's crop is expected off.

    `allow_fetch` is false everywhere a farmer is waiting on a response: the
    prediction is served from what the sweep has already cached, and a field
    with nothing cached gets the calendar answer rather than a slow one.
    """
    today = today or clock.today()
    crop = kb.crops[farm.crop]
    sown = kb.sown_on(farm.crop, farm.sowing_date, farm.date_basis, getattr(farm, "state", None))

    # The crop calendar's own bounds. A thermal prediction is clamped to these,
    # because a temperature series with a hole in it should move the estimate,
    # not replace the agronomy.
    earliest = earliest_harvest(crop, sown)
    latest = sown + timedelta(days=int(crop["season_ends_das"]))
    calendar = Harvest(on=latest, basis="calendar")

    # What the satellite already saw beats anything computed. The sweep stores
    # it on the field so a read never has to go looking.
    seen = getattr(farm, "harvest_seen_on", None)
    if seen is None and ndvi:
        seen = _senesced(ndvi, sown, earliest)
    if seen and seen >= earliest:
        return Harvest(on=seen, basis="observed")

    target = crop.get("gdd_to_harvest")
    base = crop.get("gdd_base")
    if target is None or base is None:
        return calendar

    days = (fetch_series(farm.lat, farm.lon, sown, today=today) if allow_fetch
            else read_series(farm.lat, farm.lon, sown))
    if not days:
        return calendar

    cap = float(crop.get("gdd_cap", DEFAULT_CAP_C))
    so_far = gdd(days, float(base), cap)
    counted = len(days)

    if so_far >= target:
        # Already there: find the day the total was reached.
        run = 0.0
        for on in sorted(days):
            run += day_gdd(*days[on], float(base), cap)
            if run >= target:
                return Harvest(on=_clamp(on, earliest, latest), basis="thermal",
                               gdd=so_far, gdd_target=target, days_counted=counted)

    # Not yet: carry on at the rate this field has been warming lately.
    recent = [days[d] for d in sorted(days)[-14:]]
    rate = sum(day_gdd(lo, hi, float(base), cap) for lo, hi in recent) / len(recent) if recent else 0.0
    if rate <= 0:
        return calendar
    ahead = math.ceil((target - so_far) / rate)
    return Harvest(on=_clamp(today + timedelta(days=ahead), earliest, latest), basis="thermal",
                   gdd=so_far, gdd_target=target, days_counted=counted)


def _clamp(on: date, earliest: date, latest: date) -> date:
    return max(earliest, min(on, latest))
