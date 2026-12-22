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
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import config
from app.models import Farm, FarmDevice

TOKEN_PREFIX = "ark_"
"""Every token starts with this, so one found in a log or a config file is
recognisable as an AnnRakshak device key and can be revoked on sight."""

KINDS = ("trap", "sensor", "both")


class DeviceError(ValueError):
    """Something a caller asked for that cannot be done (too many, wrong kind)."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def mint(db: Session, farm: Farm, *, label: str, kind: str, created_by: int | None) -> tuple[FarmDevice, str]:
    """Make a device credential for this farm and return it with its one and
    only sight of the token."""
    if kind not in KINDS:
        raise DeviceError(f"a device is a trap, a sensor or both — not {kind}")
    live = db.scalar(select(func.count(FarmDevice.id)).where(
        FarmDevice.farm_id == farm.id, FarmDevice.revoked_at.is_(None))) or 0
    if live >= config.MAX_DEVICES_PER_FARM:
        raise DeviceError(f"this field already has {live} devices; revoke one first")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    device = FarmDevice(farm_id=farm.id, label=label.strip()[:60], kind=kind,
                        token_hash=_hash(token), token_prefix=token[:12], created_by=created_by)
    db.add(device)
    db.commit()
    return device, token


def revoke(db: Session, device: FarmDevice) -> FarmDevice:
    """Stop it posting. The readings it has already written stay: they are the
    field's record, not the device's property."""
    if device.revoked_at is None:
        device.revoked_at = datetime.now(UTC)
        db.commit()
    return device


def device_from_token(db: Session, token: str | None) -> FarmDevice | None:
    """The live device behind a bearer token, or None."""
    if not token or not token.startswith(TOKEN_PREFIX):
        return None
    device = db.scalar(select(FarmDevice).where(FarmDevice.token_hash == _hash(token)))
    if device is None or device.revoked_at is not None:
        return None
    return device


def may_write(device: FarmDevice, what: str) -> bool:
    """A trap counter has no business writing weather, and the other way round.
    The kind is not a label on a list — it is what the credential may do."""
    return device.kind == "both" or device.kind == what


def note_post(db: Session, device: FarmDevice, readings: int) -> None:
    """Remember that it spoke, and how much it said, so its owner can see a
    device that has gone quiet."""
    device.last_seen_at = datetime.now(UTC)
    device.readings = (device.readings or 0) + readings


def is_quiet(device: FarmDevice, now: datetime | None = None) -> bool:
    """Has it stopped speaking? A flat battery looks exactly like a night with
    no moths unless somebody says so."""
    if device.last_seen_at is None:
        return True
    now = now or datetime.now(UTC).replace(tzinfo=None)
    return now - device.last_seen_at.replace(tzinfo=None) > timedelta(hours=config.DEVICE_QUIET_HOURS)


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


def list_for_farm(db: Session, farm_id: int) -> list[FarmDevice]:
    return list(db.scalars(select(FarmDevice).where(FarmDevice.farm_id == farm_id)
                           .order_by(FarmDevice.revoked_at.is_not(None), FarmDevice.id)).all())
