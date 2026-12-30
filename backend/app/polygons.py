# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Field polygons at the satellite provider, and taking them down again.

Each field with a crop in it has a polygon at AgroMonitoring (engine/satellite.py):
a square around the farmer's own spot, held on somebody else's server under this
app's account. Clearing `farm.agro_polygon_id` only forgot which one it was. A
farmer who erased their account, deleted a field or moved its spot left the old
square, exact to a metre, with the provider for good.

So a polygon is let go in two steps. `let_go` writes its id down in the same
transaction that takes it off the field, and `delete_due` deletes it at the
provider after the commit. The id is kept until the provider says it is gone,
and the watcher tries again each cycle: a provider that is down on the day a
farmer leaves does not get to keep their field."""

from __future__ import annotations

import logging
from datetime import timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app import clock
from app.engine import satellite
from app.models import ERASED_NAME, Farm, PolygonToDelete

log = logging.getLogger("annrakshak.polygons")

POLYGON_ID_MAX = 40
"""The width of farm.agro_polygon_id, pinned by test_column_widths."""
AT_ONCE = 50
"""The most one pass deletes; the rest wait for the next."""
LONGEST_WAIT_H = 24


def let_go(db: Session, farm: Farm) -> None:
    """Take the polygon off this field and write it down to be deleted. Part
    of the caller's transaction; `delete_due` once it is committed."""
    if farm.agro_polygon_id:
        db.add(PolygonToDelete(polygon_id=farm.agro_polygon_id))
        farm.agro_polygon_id = None


def delete_due(db: Session) -> int:
    """Delete at the provider every polygon whose turn has come; how many went.

    Stops at the first failure: with the provider down the others would fail
    too, each after its own wait, while a farmer looks at a spinner. A failed
    one is tried again after an hour, then two, then four, up to a day."""
    if not satellite.configured():
        return 0
    # Erased before polygons were deleted at all: still written on the field.
    for farm in db.scalars(select(Farm).where(Farm.farmer_name == ERASED_NAME, Farm.user_id.is_(None),
                                              Farm.agro_polygon_id.is_not(None)).limit(AT_ONCE)).all():
        let_go(db, farm)
    db.commit()
    gone = 0
    for row in db.scalars(select(PolygonToDelete).where(PolygonToDelete.next_try <= clock.now())
                          .order_by(PolygonToDelete.next_try, PolygonToDelete.id).limit(AT_ONCE)).all():
        satellite.forget(row.polygon_id)
        try:
            satellite.delete_polygon(row.polygon_id)
        except satellite.SatelliteUnavailable as e:
            row.tries += 1
            row.next_try = clock.now() + timedelta(hours=min(2 ** (row.tries - 1), LONGEST_WAIT_H))
            db.commit()
            log.warning("field polygon not deleted at the provider yet (try %d): %s", row.tries, e)
            break
        db.execute(delete(PolygonToDelete).where(PolygonToDelete.id == row.id))
        db.commit()
        gone += 1
    return gone


def after_commit(db: Session) -> None:
    """delete_due for a request that has already done its work: whatever goes
    wrong here, the field is gone and the watcher will finish the job."""
    try:
        delete_due(db)
    except Exception:  # noqa: BLE001
        db.rollback()
        log.exception("deleting field polygons at the provider")


def ensure(db: Session, farm: Farm) -> str | None:
    """The field's polygon id, drawn at the provider the first time.

    Never for a field whose farmer has been erased. The provider takes seconds
    to answer, and in that time the farmer may erase the account or move the
    spot: the id is saved only if the field is still where the square was
    drawn, and a square that is no longer wanted is let go instead."""
    if farm.agro_polygon_id or not satellite.configured() or farm.farmer_name == ERASED_NAME:
        return farm.agro_polygon_id
    farm_id, lat, lon = farm.id, farm.lat, farm.lon
    p = satellite.create_polygon(f"annrakshak-farm-{farm_id}", lat, lon, farm.area_acres * 0.4047)
    polygon_id = str(p.get("id") or "")
    # The provider's id, straight from their response, into a 40-wide column.
    # Theirs are 24-character ObjectIds today, but nothing here guarantees
    # that, and a longer one would fail the write for every farm at once. An
    # id we cannot store is the same as no polygon: the satellite panel says
    # it is unavailable and the rest of the watcher carries on.
    if not polygon_id or len(polygon_id) > POLYGON_ID_MAX:
        return None
    saved = db.execute(update(Farm).where(
        Farm.id == farm_id, Farm.agro_polygon_id.is_(None), Farm.farmer_name != ERASED_NAME,
        Farm.lat == lat, Farm.lon == lon).values(agro_polygon_id=polygon_id)
        .execution_options(synchronize_session=False)).rowcount
    if not saved:
        db.add(PolygonToDelete(polygon_id=polygon_id))
    # Now, and not with whatever the caller does next: the square exists at the
    # provider already, and a request that failed after this one drew another
    # for the same field each time it was tried.
    db.commit()
    db.refresh(farm, ["agro_polygon_id"])
    return polygon_id if saved else None
