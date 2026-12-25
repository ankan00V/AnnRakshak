# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""What a trap counter or a field probe posts, and the only way in for one.

Everything else in this app is a browser with a session cookie. A device is not
a browser: it sits in a field on a solar panel, it has no one-time code to
read, and it has to be able to post at three in the morning without logging
the farmer's phone out. So this is the one router that authenticates with a
bearer token (app/devices.py) instead of the session, and it can do exactly two
things with it — write a trap count and write daily sensor readings for the one
farm the token belongs to.

    curl -X POST https://host/api/device/sensor \\
         -H "Authorization: Bearer ark_..." \\
         -H "Content-Type: application/json" \\
         -d '{"readings": [{"on": "2026-07-14", "rh_max": 94, "leaf_wetness_h": 12}]}'

See docs/INTEGRATIONS.md for the whole contract, and
scripts/simulate_device.py for a device that speaks it.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock, config, devices, services
from app.db import get_db
from app.kb import KB, get_kb
from app.limits import limit
from app.models import Farm, FarmDevice, SensorReading, TrapReading

log = logging.getLogger("annrakshak.device")
router = APIRouter(prefix="/api/device", tags=["device"])


def _bearer(authorization: str | None) -> str | None:
    """The token out of an Authorization header, or None.

    Case is not fixed by the standard and firmware is written by people with
    other things on their minds, so "Bearer", "bearer" and a stray second space
    all work. Nothing else does: a token in a query string would be written to
    every access log between the field and here."""
    if not authorization:
        return None
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return value.strip() or None


def caller(request: Request, authorization: str | None = Header(default=None),
           db: Session = Depends(get_db)) -> tuple[FarmDevice, Farm]:
    """The device behind this request and the farm it writes to.

    The rate limit is counted per device rather than per IP: a village shares
    one mobile tower, and a per-IP bucket there would have one farmer's trap
    counter locking out the next farmer's."""
    device = devices.device_from_token(db, _bearer(authorization))
    if device is None:
        raise HTTPException(401, "unknown or revoked device token",
                            headers={"WWW-Authenticate": "Bearer"})
    limit(f"device:{device.id}", config.MAX_DEVICE_POSTS_PER_HOUR, 3600)
    farm = db.get(Farm, device.farm_id)
    if farm is None:  # the field was deleted under it
        raise HTTPException(404, "this device's field no longer exists")
    return device, farm


@router.get("/hello")
def hello(both: tuple[FarmDevice, Farm] = Depends(caller)):
    """What am I, and which field am I on?

    The first call anyone makes after flashing a token into a device, and the
    one that says whether the token is still live without writing anything."""
    device, farm = both
    return {
        "device": devices.device_view(device),
        "farm": {"id": farm.id, "crop": farm.crop, "district": farm.district, "village": farm.village},
        "accepts": ["traps"] * devices.may_write(device, "trap") + ["sensor"] * devices.may_write(device, "sensor"),
        "max_readings_per_post": config.MAX_SENSOR_DAYS_PER_POST,
    }


class DeviceTrapIn(BaseModel):
    target: str = Field(min_length=1, max_length=60)
    trap_type: Literal["pheromone", "light", "yellow_sticky"] = "pheromone"
    count: int = Field(ge=0, le=100000)
    traps: int = Field(default=1, ge=1, le=100)
    nights: int = Field(default=1, ge=1, le=14)
    recorded_on: date | None = None


@router.post("/traps", status_code=201)
def post_trap(body: DeviceTrapIn, both: tuple[FarmDevice, Farm] = Depends(caller),
              db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """A night's catch from one trap set.

    The answer carries what the count did — whether it crossed the action level
    and raised an alert — because a device with a screen or an LED is worth
    telling, and because the person testing one needs to see it. A field with
    no crop standing keeps the count and scores nothing, and `why` says so."""
    device, farm = both
    if not devices.may_write(device, "trap"):
        raise HTTPException(403, "this device is not registered for trap counts")
    if body.target not in kb.targets or kb.targets[body.target]["crop"] != farm.crop:
        raise HTTPException(422, f"{body.target} is not a {farm.crop} pest")
    today = clock.today()
    on = body.recorded_on or today
    if on > today:
        raise HTTPException(422, "a trap cannot be read in the future")
    reading = body.model_dump(exclude={"recorded_on"}) | {"recorded_on": on}
    # A device that lost the answer sends the same count again. The score would
    # not change, but the officer's list of catches would show the night twice.
    # The same device, that is: two traps with the same catch are two readings.
    resent = db.scalar(select(TrapReading.id).where(
        TrapReading.farm_id == farm.id, TrapReading.season_no == farm.season_no,
        TrapReading.device_id == device.id,
        *(getattr(TrapReading, k) == v for k, v in reading.items())).limit(1)) is not None
    if not resent:
        db.add(TrapReading(farm_id=farm.id, season_no=farm.season_no, device_id=device.id, **reading))
    devices.note_post(db, device, 0 if resent else 1)
    db.commit()
    risk = services.run_risk(db, kb, farm, today)
    return {"stored": 0 if resent else 1, "fired": risk["fired"], "alerts_issued": len(risk["issued"]),
            "why": risk["why"]}


class DeviceSensorIn(BaseModel):
    on: date
    rh_max: float | None = Field(default=None, ge=0, le=100)
    t_min: float | None = Field(default=None, ge=-10, le=55)
    t_max: float | None = Field(default=None, ge=-10, le=55)
    rain_mm: float | None = Field(default=None, ge=0, le=1000)
    leaf_wetness_h: float | None = Field(default=None, ge=0, le=24)
    soil_ph: float | None = Field(default=None, ge=3, le=11)
    soil_moisture_pct: float | None = Field(default=None, ge=0, le=100)


class DeviceSensorBatch(BaseModel):
    readings: list[DeviceSensorIn] = Field(min_length=1, max_length=config.MAX_SENSOR_DAYS_PER_POST)
    """Capped: a device catching up after a month of no signal fits, and a
    stuck loop cannot post a million days in one request."""


@router.post("/sensor", status_code=201)
def post_sensor(body: DeviceSensorBatch, both: tuple[FarmDevice, Farm] = Depends(caller),
                db: Session = Depends(get_db), kb: KB = Depends(get_kb)):
    """Daily summaries from a probe or a weather station on this field."""
    device, farm = both
    if not devices.may_write(device, "sensor"):
        raise HTTPException(403, "this device is not registered for sensor readings")
    try:
        stored = services.store_sensor_readings(db, farm, [r.model_dump(exclude_unset=True) for r in body.readings])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    devices.note_post(db, device, stored)
    db.commit()
    return {"stored": stored, "farm_id": farm.id}


@router.get("/readings")
def recent(both: tuple[FarmDevice, Farm] = Depends(caller), db: Session = Depends(get_db)):
    """The last fortnight this field has on record, so a device can see what the
    server already has and send only what is missing after an outage."""
    device, farm = both
    rows = db.scalars(
        select(SensorReading).where(SensorReading.farm_id == farm.id,
                                    SensorReading.season_no == farm.season_no)
        .order_by(SensorReading.on.desc()).limit(14)
    ).all()
    return [{"on": r.on.isoformat(), "rh_max": r.rh_max, "t_min": r.t_min, "t_max": r.t_max,
             "rain_mm": r.rain_mm, "leaf_wetness_h": r.leaf_wetness_h,
             "soil_ph": r.soil_ph, "soil_moisture_pct": r.soil_moisture_pct} for r in rows]
