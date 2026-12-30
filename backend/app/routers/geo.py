# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Where the farm is (app/geo.py) — used by the sign-up screens.

  GET /api/geo/places               every state and district (Government's LGD list)
  GET /api/geo/reverse?lat=&lon=    the state, district and village at a point
                                    (&state=&district=&village= what the browser found)
  GET /api/geo/search?q=            villages and towns in India matching a name

Open to signed-out visitors: this is what sign-up asks before an account exists.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app import geo
from app.limits import client_ip, limit, place

router = APIRouter(prefix="/api/geo", tags=["geo"])


@router.get("/places")
def all_places():
    return {"states": [{"name": s, "districts": v["districts"]} for s, v in geo.places().items()]}


SOUTH, NORTH, WEST, EAST = geo.INDIA


@router.get("/reverse")
def reverse(request: Request, lat: float = Query(ge=SOUTH, le=NORTH), lon: float = Query(ge=WEST, le=EAST),
            state: str | None = Query(None, max_length=120), district: str | None = Query(None, max_length=120),
            village: str | None = Query(None, max_length=120)):
    """The place at a point. The names, when given, are what the farmer's own
    browser was told by BigDataCloud (app/geo.py says why it asks and we do
    not); this matches them to the Government's list, and asks OpenStreetMap
    itself only when the browser got nothing.

    Refused outright for a point outside India: anywhere on the globe made
    this a free geocoder for whoever found it, paid for in this server's
    standing with the services it asks."""
    limit(f"geo:{client_ip(request)}", 60, 300)
    found = {"state": state, "district": district, "village": village}
    return geo.reverse(lat, lon, found, asker=place(request)) or {"state": None, "district": None, "village": None, "source": None}


@router.get("/search")
def search(request: Request, q: str = Query(min_length=2, max_length=80)):
    limit(f"geo:{client_ip(request)}", 60, 300)
    return {"results": geo.search(q, asker=place(request))}
