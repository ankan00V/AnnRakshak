"""Where the farm is (app/geo.py) — used by the sign-up screens.

  GET /api/geo/places               every state and district (Government's LGD list)
  GET /api/geo/reverse?lat=&lon=    the state, district and village at a point
  GET /api/geo/search?q=            villages and towns in India matching a name

Open to signed-out visitors: this is what sign-up asks before an account exists.
"""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from app import geo
from app.limits import client_ip, limit

router = APIRouter(prefix="/api/geo", tags=["geo"])


@router.get("/places")
def all_places():
    return {"states": [{"name": s, "districts": v["districts"]} for s, v in geo.places().items()]}


SOUTH, NORTH, WEST, EAST = geo.INDIA


@router.get("/reverse")
def reverse(request: Request, lat: float = Query(ge=SOUTH, le=NORTH), lon: float = Query(ge=WEST, le=EAST)):
    """Refused outright for a point outside India: anywhere on the globe made
    this a free geocoder for whoever found it, paid for in this server's
    standing with the services it asks."""
    limit(f"geo:{client_ip(request)}", 60, 300)
    return geo.reverse(lat, lon) or {"state": None, "district": None, "village": None}


@router.get("/search")
def search(request: Request, q: str = Query(min_length=2, max_length=80)):
    limit(f"geo:{client_ip(request)}", 60, 300)
    return {"results": geo.search(q)}
