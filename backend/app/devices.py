# Copyright (c) 2026 Ankan Ghosh
# All rights reserved.

"""Credentials for the things in the field: pheromone traps that count moths
and probes that read the canopy.

Why these are not sessions. A device cannot sign in the way a person does: the
sign-in is a one-time code to a phone, a session lasts a day, and one account
holds one live session — so a probe signing in every morning would log the
farmer's own phone out, every morning. A device token is the opposite of a
session: it belongs to one field rather than to a person, it does not expire on
a clock, it can write readings and nothing else, and it can be revoked on its
own without touching anybody's sign-in.

Only the SHA-256 of a token is stored, exactly as for a session (auth.py). The
token is shown once, when the device is made, and cannot be recovered — a lost
one is revoked and a new one issued, which is also what you want when a trap
counter is stolen out of a field.

A farmer's key lasts until they stop it. An officer's lasts as long as the
work it was made for: while the case on that field is on their desk, or while
they supervise the district the field is in (auth.works_farm). An officer
often hangs the trap, so they may make a key; but what it writes raises this
farmer's warnings, and a key that outlived the case, a reassignment and the
officer's own badge was a way into the field with nobody answering for it. It
is checked whenever the key is used or listed, rather than in each of the
places a case can close or move, so a new way of closing one cannot be missed.
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import auth, clock, config
from app.models import Farm, FarmDevice, User

TOKEN_PREFIX = "ark_"
"""Every token starts with this, so one found in a log or a config file is
recognisable as an AnnRakshak device key and can be revoked on sight."""

KINDS = ("trap", "sensor", "both")


class DeviceError(ValueError):
    """Something a caller asked for that cannot be done (too many, wrong kind)."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def may_add(user: User | None, farm: Farm, db: Session) -> bool:
    """Who may give this field a device: the farmer, or the officer whose work
    it is just now. Not every officer who may read it: a case nobody has taken
    is open to the whole state."""
    if auth.may_change_farm(user, farm):
        return True
    return (user is not None and user.role == "expert" and not user.is_demo
            and not auth.is_shared_demo(farm) and auth.works_farm(user, farm, db, live=True))


def may_stop(user: User | None, device: FarmDevice, farm: Farm) -> bool:
    """The farmer stops any device in their field; an officer only one they
    added. A colleague's, or the farmer's own, is not theirs to switch off."""
    return auth.may_change_farm(user, farm) or (user is not None and device.created_by == user.id)


def _maker(db: Session, device: FarmDevice) -> User | None:
    return db.get(User, device.created_by) if device.created_by else None


def _by_an_officer(db: Session, device: FarmDevice) -> bool:
    maker = _maker(db, device)
    return maker is not None and maker.role == "expert"


def _office_line(db: Session, device: FarmDevice, farm: Farm, action: str, *, by: User | None,
                 **detail) -> None:
    """An officer's key is the office's business, so its making and its end go
    in the office's record. A farmer's own devices are not."""
    from app import office  # noqa: PLC0415  (office reads this module for the farm page)

    actor = by if by is not None and by.role == "expert" else None
    office.record(db, actor=actor, demo=None if actor else bool(farm.is_demo), action=action, subject="farm",
                  subject_id=farm.id, detail={"device_id": device.id, "kind": device.kind, **detail})


def end_if_lapsed(db: Session, device: FarmDevice, *, named: bool = True) -> FarmDevice:
    """Stop an officer's device whose officer no longer works this field.

    Stopped for good rather than refused for now: if the case came back to the
    same desk later, a key everybody had been shown as ended would otherwise
    start writing again with nobody having asked for it. `named=False`: the
    officer is closing their account, and their name is what they asked to have
    removed."""
    if device.revoked_at is not None or not _by_an_officer(db, device):
        return device
    farm = db.get(Farm, device.farm_id)
    maker = _maker(db, device)
    if farm is not None and not auth.works_farm(maker, farm, db, live=True):
        device.revoked_at = clock.now()
        _office_line(db, device, farm, "device_ended", by=None, **({"added_by": maker.name} if named else {}))
        db.commit()
    return device


def mint(db: Session, farm: Farm, *, label: str, kind: str, by: User | None) -> tuple[FarmDevice, str]:
    """Make a device credential for this farm and return it with its one and
    only sight of the token."""
    if kind not in KINDS:
        raise DeviceError(f"a device is a trap, a sensor or both — not {kind}")
    live = sum(1 for d in list_for_farm(db, farm.id) if d.revoked_at is None)
    if live >= config.MAX_DEVICES_PER_FARM:
        raise DeviceError(f"this field already has {live} devices; revoke one first")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    device = FarmDevice(farm_id=farm.id, label=label.strip()[:60], kind=kind,
                        token_hash=_hash(token), token_prefix=token[:12], created_by=by.id if by else None)
    db.add(device)
    db.flush()
    if _by_an_officer(db, device):
        _office_line(db, device, farm, "add_device", by=by)
    db.commit()
    return device, token


def revoke(db: Session, device: FarmDevice, farm: Farm, *, by: User | None) -> FarmDevice:
    """Stop it posting. The readings it has already written stay: they are the
    field's record, not the device's property."""
    if device.revoked_at is None:
        device.revoked_at = clock.now()
        if _by_an_officer(db, device):
            _office_line(db, device, farm, "stop_device", by=by,
                         stopped_by="officer" if by is not None and by.role == "expert" else "farmer")
        db.commit()
    return device


def device_from_token(db: Session, token: str | None) -> FarmDevice | None:
    """The live device behind a bearer token, or None."""
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    device = db.scalar(select(FarmDevice).where(FarmDevice.token_hash == _hash(token)))
    if device is None or end_if_lapsed(db, device).revoked_at is not None:
        return None
    return device


def may_write(device: FarmDevice, what: str) -> bool:
    """A trap counter has no business writing weather, and the other way round.
    The kind is not a label on a list — it is what the credential may do."""
    return device.kind == "both" or device.kind == what


def note_post(db: Session, device: FarmDevice, readings: int) -> None:
    """Remember that it spoke, and how much it said, so its owner can see a
    device that has gone quiet."""
    device.last_seen_at = clock.now()
    device.readings = (device.readings or 0) + readings


def is_quiet(device: FarmDevice, now: datetime | None = None) -> bool:
    """Has it stopped speaking? A flat battery looks exactly like a night with
    no moths unless somebody says so."""
    if device.last_seen_at is None:
        return True
    now = now or clock.now()
    return now - device.last_seen_at > timedelta(hours=config.DEVICE_QUIET_HOURS)


def device_view(device: FarmDevice, *, token: str | None = None) -> dict:
    """One device as its owner sees it. `token` is passed exactly once, in the
    answer to the request that made it."""
    return {
        "id": device.id,
        "farm_id": device.farm_id,
        "label": device.label,
        "kind": device.kind,
        "token_prefix": device.token_prefix,
        "created_at": device.created_at.isoformat() if device.created_at else None,
        "last_seen_at": device.last_seen_at.isoformat() if device.last_seen_at else None,
        "quiet": is_quiet(device),
        "readings": device.readings or 0,
        "revoked": device.revoked_at is not None,
        **({"token": token} if token else {}),
    }


def owner_view(db: Session, device: FarmDevice, farm: Farm, viewer: User | None, *,
               token: str | None = None) -> dict:
    """One device for whoever manages the field: who added it, and whether
    this viewer may stop it. The farmer never typed in a key an officer hung,
    so the list has to say whose it is."""
    maker = _maker(db, device)
    return device_view(device, token=token) | {
        "added_by": maker.name if maker else None,
        "by_officer": maker is not None and maker.role == "expert",
        "yours": viewer is not None and device.created_by == viewer.id,
        "may_stop": may_stop(viewer, device, farm),
    }


def list_for_farm(db: Session, farm_id: int) -> list[FarmDevice]:
    """Live ones first. An officer's key that has run out is stopped here too:
    a trap that never posts again must not be listed as working."""
    rows = [end_if_lapsed(db, d) for d in db.scalars(
        select(FarmDevice).where(FarmDevice.farm_id == farm_id).order_by(FarmDevice.id)).all()]
    return sorted(rows, key=lambda d: (d.revoked_at is not None, d.id))
